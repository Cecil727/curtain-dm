"""检索 HTTP 面（``/api/retrieval``：F-01-2 / F-02-1 的公共检索底座；排期 D4R1 拍板 #3/#8）。

职责边界：

- 本文件是 **HTTP 门面**：请求 / 响应契约、错误码映射；检索编排一律走
  ``app.core.console``（core 层 ⛔ 不含 HTTP 概念，架构文档 §4.1）。
- ``main.py`` 只做一行聚合注册。
- 并发口径（复盘 S4）：config / db / 嵌入等阻塞读一律经 ``asyncio.to_thread``，
  ⛔ 不在事件循环里直接调用。
- 错误体沿用 R1 范式：**顶层** ``{errorCode, message}``（⛔ 不套 ``detail`` 外壳），
  路由类模式与 ``system.py`` / ``tasks.py`` 同款（复刻而非 import 私有实现）。

两个端点
--------

| 方法 | 路径 | 契约 |
|---|---|---|
| POST | ``/api/retrieval/search`` | 入参 ``{query 非空≤4000字, topK 1..20=8, scope global/module/npc, includeContext bool}`` → ``{hits:[{docId,titlePath,score,channel,scope}], context?}`` |
| GET | ``/api/retrieval/corpus-meta`` | 主源 manifest.json → ``{corpusVersion, docCount, chunkCount, builtAt, sourceStatement, navPageCount, aliasCount, spellMetaCount, navEdgesCount}`` |

行为口径（拍板 #3）：

- ``scope=global`` → 随包真库（``resolve_resources_root()`` 下）；缺失 / 打不开 →
  **500 ``CORPUS_NOT_FOUND``**（⛔ 不静默空态）；
- ``scope=module`` → ``require_active_profile()``（409 ``PROFILE_REQUIRED``）→
  ``save/<档案>/module-kb.db``；**库文件不存在 = 合法空态 → 空 hits**（⛔ 不是错误）；
- ``scope=npc`` → **501 ``NOT_IMPLEMENTED``** 结构化占位（NPC 记忆点库 Day 6）；
- ⛔ 单次调用单 scope 单库；⛔ 不 ATTACH / 不跨库 JOIN（F-03-7 不串台红线）。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi import APIRouter, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

# 契约模型复用 R1 声明的 ApiErrorResponse（同 llm.py：错误体形状必须全站唯一）
from app.api.modules.system import ERROR_CODE_CONFIG_INVALID, ApiErrorResponse

# 409 的 PROFILE_REQUIRED 是 D3-R3 既有码（拍板 #9），此处**复用**而非新增
from app.api.modules.tasks import ERROR_CODE_PROFILE_REQUIRED
from app.core import config as config_core
from app.core.console import corpus_assets
from app.core.console.error_codes import (
    ERROR_CODE_CORPUS_NOT_FOUND,
    ERROR_CODE_NOT_IMPLEMENTED,
    ERROR_CODE_RETRIEVAL_INVALID,
)
from app.core.console.knowledge import (
    DEFAULT_TOP_K,
    MAX_QUERY_CHARS,
    MAX_TOP_K,
    MIN_TOP_K,
    SCOPE_MODULE,
    CorpusUnavailableError,
    ScopeNotImplementedError,
    search_scope_result,
)

_CAMEL_CONFIG = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

_API_PREFIX = "/api/retrieval"

#: 请求体结构非法（query 空 / 超长、topK 越界、scope 非法、未知字段）→ 422
_VALIDATION_ERROR_CODES: dict[str, str] = {
    f"{_API_PREFIX}/search": ERROR_CODE_RETRIEVAL_INVALID,
}

SearchScope = Literal["global", "module", "npc"]
"""检索范围（与 ``app.core.console.knowledge.SCOPES`` 同源，防漂移测试覆盖）。"""


class RetrievalSearchRequest(BaseModel):
    """``POST /api/retrieval/search`` 请求体（全 camelCase）。"""

    model_config = _CAMEL_CONFIG

    query: str = Field(
        min_length=1,
        max_length=MAX_QUERY_CHARS,
        description="检索问题（非空，≤4000 字：PRD 待确认 #3 本轮默认口径）",
    )
    top_k: int = Field(
        default=DEFAULT_TOP_K,
        ge=MIN_TOP_K,
        le=MAX_TOP_K,
        description="返回条数（1..20，默认 8：F-01-2 Top-5~10 口径）",
    )
    scope: SearchScope = Field(
        default="global",
        description="检索范围：global（随包规则库）/ module（当前档案模组库）/ npc（本轮 501）",
    )
    include_context: bool = Field(
        default=False,
        description="是否附 small-to-big 组装上下文（含来源行）",
    )

    @field_validator("query")
    @classmethod
    def _reject_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("不能为空")
        return value


class RetrievalHitPayload(BaseModel):
    """一条命中（``channel``：单通道 = ``fts`` / ``vec``，双通道命中 = ``hybrid``）。"""

    model_config = _CAMEL_CONFIG

    doc_id: str
    title_path: str | None = None
    score: float
    channel: str
    scope: str


class RetrievalSearchResponse(BaseModel):
    """``POST /api/retrieval/search`` 响应契约。

    ``context`` 仅在 ``includeContext=true`` 时出现（未请求时字段整体省略，
    见路由的 ``response_model_exclude_unset``）。
    """

    model_config = _CAMEL_CONFIG

    hits: list[RetrievalHitPayload]
    context: str | None = None


class CorpusMetaResponse(BaseModel):
    """``GET /api/retrieval/corpus-meta`` 响应契约。

    前五项必有（manifest 缺失 = 资产损坏 → 500）；后四项 manifest 缺失可为 null。
    """

    model_config = _CAMEL_CONFIG

    corpus_version: str
    doc_count: int
    chunk_count: int
    built_at: str
    source_statement: str
    nav_page_count: int | None = None
    alias_count: int | None = None
    spell_meta_count: int | None = None
    nav_edges_count: int | None = None


class _ApiError(Exception):
    """模块内业务错误：由 :class:`_RetrievalApiRoute` 统一转成 ``ApiErrorResponse``。"""

    def __init__(self, status_code: int, error_code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.message = message


def _error_response(status_code: int, error_code: str, message: str) -> JSONResponse:
    """构造统一错误响应（顶层 ``errorCode`` / ``message``）。"""
    payload = ApiErrorResponse(error_code=error_code, message=message)
    return JSONResponse(status_code=status_code, content=payload.model_dump(by_alias=True))


def _describe_request_error(exc: RequestValidationError) -> str:
    """把框架 422 详情压成一行中文说明（只给字段路径 + 错误类型，不回显输入值）。"""
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ())) or "body"
        parts.append(f"{location}：{error.get('msg', '取值非法')}")
    return "请求体不符合契约（" + "；".join(parts) + "）" if parts else "请求体不符合契约"


class _RetrievalApiRoute(APIRoute):
    """本模块专用路由类：把框架 422 与模块内业务错误统一成 ``ApiErrorResponse``。"""

    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        """包一层处理器，把三类异常转成统一错误体（顶层 errorCode / message）。"""
        original_handler = super().get_route_handler()

        async def wrapped(request: Request) -> Response:
            try:
                return await original_handler(request)
            except _ApiError as exc:
                return _error_response(exc.status_code, exc.error_code, exc.message)
            except RequestValidationError as exc:
                error_code = _VALIDATION_ERROR_CODES.get(
                    request.url.path, ERROR_CODE_RETRIEVAL_INVALID
                )
                return _error_response(422, error_code, _describe_request_error(exc))
            except config_core.ConfigCorruptError as exc:
                # 复盘 S7：读 config 损坏不得漏出框架裸 500（复用 CONFIG_INVALID，⛔ 不新增码）
                return _error_response(
                    500,
                    ERROR_CODE_CONFIG_INVALID,
                    f"配置文件损坏或与当前版本不兼容，请检查数据目录下的 config.json（{exc}）",
                )

        return wrapped


router = APIRouter(prefix=_API_PREFIX, tags=["retrieval"], route_class=_RetrievalApiRoute)


@router.post(
    "/search",
    response_model=RetrievalSearchResponse,
    response_model_exclude_unset=True,
    summary="知识库检索（全局 / 当前档案模组库）",
    description=(
        "单次调用**单 scope 单库**检索（BM25 \u222a KNN \u2192 RRF 合并）。"
        "`includeContext=true` 时附 small-to-big 组装上下文（含来源行）。"
        "`scope=global` 资产缺失 → 500 `CORPUS_NOT_FOUND`；"
        "`scope=module` 未建档 → 409 `PROFILE_REQUIRED`，模组库文件不存在 = 空命中（合法空态）；"
        "`scope=npc` → 501 `NOT_IMPLEMENTED`（Day 6 交付）。"
    ),
    responses={
        409: {"model": ApiErrorResponse, "description": "无激活档案（PROFILE_REQUIRED，仅 scope=module）"},
        422: {"model": ApiErrorResponse, "description": "请求体非法（RETRIEVAL_INVALID）"},
        500: {"model": ApiErrorResponse, "description": "全局知识库资产缺失（CORPUS_NOT_FOUND）"},
        501: {"model": ApiErrorResponse, "description": "scope=npc 结构化占位（NOT_IMPLEMENTED）"},
    },
)
async def retrieval_search(payload: RetrievalSearchRequest) -> RetrievalSearchResponse:
    """``POST /api/retrieval/search``：单库混合检索（可选小到大上下文）。"""
    profile: str | None = None
    if payload.scope == SCOPE_MODULE:
        # scope=module 是**档案级**检索：单一读取入口 require_active_profile()（409 语义既有）
        try:
            profile = await asyncio.to_thread(config_core.require_active_profile)
        except config_core.ProfileRequiredError as exc:
            raise _ApiError(409, ERROR_CODE_PROFILE_REQUIRED, str(exc)) from exc
    try:
        result = await asyncio.to_thread(
            search_scope_result,
            payload.query,
            scope=payload.scope,
            profile=profile,
            top_k=payload.top_k,
            include_context=payload.include_context,
        )
    except ScopeNotImplementedError as exc:
        raise _ApiError(501, ERROR_CODE_NOT_IMPLEMENTED, str(exc)) from exc
    except CorpusUnavailableError as exc:
        raise _ApiError(500, ERROR_CODE_CORPUS_NOT_FOUND, str(exc)) from exc

    hits = [RetrievalHitPayload(**hit.to_payload()) for hit in result.hits]
    if payload.include_context:
        # context 字段**整体出现**（含零命中时的空串），未请求时字段省略
        return RetrievalSearchResponse(hits=hits, context=result.context)
    return RetrievalSearchResponse(hits=hits)


@router.get(
    "/corpus-meta",
    response_model=CorpusMetaResponse,
    summary="全局知识库版本信息",
    description=(
        "主源 = 随包 `resources/corpus-gpl/manifest.json`（构建期 D3-R2 产物）。"
        "文件缺失 / JSON 解析失败 / 必有字段缺失 → 500 `CORPUS_NOT_FOUND`。"
        "后四项（navPageCount / aliasCount / spellMetaCount / navEdgesCount）manifest 缺失时为 null。"
    ),
    responses={
        500: {"model": ApiErrorResponse, "description": "全局知识库资产缺失或损坏（CORPUS_NOT_FOUND）"}
    },
)
async def get_corpus_meta() -> CorpusMetaResponse:
    """``GET /api/retrieval/corpus-meta``：语料版本信息（只读展示口径，F-01-1）。"""
    try:
        info = await asyncio.to_thread(corpus_assets.read_corpus_assets)
    except corpus_assets.CorpusAssetError as exc:
        raise _ApiError(500, ERROR_CODE_CORPUS_NOT_FOUND, str(exc)) from exc
    return CorpusMetaResponse(**info.to_payload())


__all__ = [
    "CorpusMetaResponse",
    "RetrievalHitPayload",
    "RetrievalSearchRequest",
    "RetrievalSearchResponse",
    "SearchScope",
    "get_corpus_meta",
    "retrieval_search",
    "router",
]