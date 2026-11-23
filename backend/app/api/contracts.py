"""HTTP 错误契约与路由异常转换的单一出处。

架构文档 §4.1：模块各自声明路由配置；错误体固定为顶层
``{errorCode, message}``，不套 ``detail`` 外壳。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import ClassVar

from fastapi import Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from app.core import config as config_core
from app.core import prepare_source
from app.core.console import session_store

# 原 system.py 的 canonical 定义；公共 API 层所有模块从此处直接导入。
ERROR_CODE_CONFIG_INVALID = "CONFIG_INVALID"
ERROR_CODE_SESSION_CONFLICT = "SESSION_CONFLICT"
ERROR_CODE_PROFILE_BUSY = "PROFILE_BUSY"

_CAMEL_CONFIG = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


class ApiErrorResponse(BaseModel):
    """统一错误响应体（顶层 camelCase：``errorCode`` / ``message``）。

    ``message`` 是给人看的中文说明；``errorCode`` 是机器可读码，前端据此分支提示。
    ⛔ 两者都不得包含 API Key 明文。
    """

    model_config = _CAMEL_CONFIG

    error_code: str = Field(description="机器可读错误码（前端映射表见 errors.ts）")
    message: str = Field(description="中文说明（不含任何凭据明文）")


class ApiError(Exception):
    """业务 HTTP 错误，由 :class:`ContractApiRoute` 转成 ``ApiErrorResponse``。"""

    def __init__(self, status_code: int, error_code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.message = message


def error_response(status_code: int, error_code: str, message: str) -> JSONResponse:
    """构造统一错误响应（顶层 ``errorCode`` / ``message``）。"""
    payload = ApiErrorResponse(error_code=error_code, message=message)
    return JSONResponse(status_code=status_code, content=payload.model_dump(by_alias=True))


def describe_request_error(exc: RequestValidationError) -> str:
    """把框架 422 详情压成一行中文说明。

    ⛔ 只取**字段路径 + 错误类型说明**，绝不回显用户输入值——请求体里可能带着 API Key，
    一旦回显就等于明文泄露（架构文档 §一 红线 #4）。
    """
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ())) or "body"
        parts.append(f"{location}：{error.get('msg', '取值非法')}")
    return "请求体不符合契约（" + "；".join(parts) + "）" if parts else "请求体不符合契约"


class ContractApiRoute(APIRoute):
    """按模块配置捕获面，保持 ApiError → 422 → 档案 → session → config 顺序。

    为什么不用 ``app.add_exception_handler``（架构文档 §4.1）：``main.py`` 只做 router
    聚合注册，模块的响应体形状应由模块自己保证；同时让 OpenAPI 里声明的
    ``ApiErrorResponse`` 与实际响应体完全一致。
    """

    validation_error_codes: ClassVar[dict[str, str]] = {}
    default_validation_error_code: ClassVar[str] = ERROR_CODE_CONFIG_INVALID
    handle_api_error: ClassVar[bool] = True
    handle_profile_required: ClassVar[bool] = False
    profile_required_error_code: ClassVar[str] = ""
    handle_session_corrupt: ClassVar[bool] = False
    handle_config_corrupt: ClassVar[bool] = True

    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        """包一层处理器，把本模块声明的异常转成顶层错误体。"""
        original_handler = super().get_route_handler()

        async def wrapped(request: Request) -> Response:
            try:
                return await original_handler(request)
            except ApiError as exc:
                if not self.handle_api_error:
                    raise
                return error_response(exc.status_code, exc.error_code, exc.message)
            except RequestValidationError as exc:
                error_code = self.validation_error_codes.get(
                    request.url.path, self.default_validation_error_code
                )
                return error_response(422, error_code, describe_request_error(exc))
            except config_core.ProfileRequiredError as exc:
                if not self.handle_profile_required:
                    raise
                return error_response(409, self.profile_required_error_code, str(exc))
            except config_core.ProfileBusyError as exc:
                return error_response(409, ERROR_CODE_PROFILE_BUSY, str(exc))
            except prepare_source.ModuleRevisionChanged as exc:
                return error_response(409, prepare_source.REVISION_ERROR_CODE, str(exc))
            except session_store.SessionCorruptError as exc:
                if not self.handle_session_corrupt:
                    raise
                # 语义申报（复盘 C5②）：复用 CONFIG_INVALID 表达「本地数据文件损坏」
                # （session.json）——不新增码红线下取最近似既有分类；message 本身
                # 是会话文案自释，前端不会误导向 API 配置。
                return error_response(500, ERROR_CODE_CONFIG_INVALID, str(exc))
            except config_core.ConfigCorruptError as exc:
                if not self.handle_config_corrupt:
                    raise
                # 复盘 S7：配置文件损坏不得漏出框架裸 500；复用 CONFIG_INVALID，
                # OpenAPI 的 responses 声明保持原样。
                return error_response(
                    500,
                    ERROR_CODE_CONFIG_INVALID,
                    f"配置文件损坏或与当前版本不兼容，请检查数据目录下的 config.json（{exc}）",
                )

        return wrapped
