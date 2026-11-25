"""《帷幕》全局配置与模组档案持久化（core 层公共服务）。

职责边界（架构文档 §三「用户数据目录」/ §4.2）：

- 本模块是**用户数据目录**的唯一解析入口：全局配置、``save/`` 模组档案都落在
  :func:`get_data_dir()` 之下；生产态由 Tauri 壳注入 ``CURTAIN_DATA_DIR``（后续轮次
  接线），dev 态默认 ``backend/.userdata/``。
- 只做持久化与路径解析：⛔ 不 import fastapi，⛔ 不含状态码 / 错误码 / 请求体等 HTTP
  概念（HTTP 映射一律在 ``app/api/modules/*.py``）。
- 双模式 LLM 配置（PRD F-01-4）在此持久化；LLMClient 适配层（R2）**只读**取用
  （架构文档 §4.2）。
- **API Key 红线（架构文档 §一 红线 #4）**：明文 Key 只允许出现在 ① 磁盘
  ``config.json`` ② 后端进程内存；对外一律走 :func:`get_public_config`
  （``api_key`` → ``has_api_key``），⛔ 不进响应、不进日志、不进异常消息。

落盘形态（``<data_dir>/config.json``，camelCase，与 API 契约同形）::

    {
      "llm": {
        "mode": "global",
        "global": {"baseUrl": "https://api.deepseek.com",
                   "model": "deepseek-flash", "apiKey": null},
        "pages": {"play": null, "prepare": null}
      },
      "generation": {"consoleMaxTokens": 12288, "npcMaxTokens": 8192},
      "archivePolicy": "never",
      "activeProfile": null
    }

兼容口径（D2-R3）：R1 / R2 时代落盘的 ``config.json`` **没有** ``generation`` 段，
读出时按模型默认值补齐——⛔ 不报错、⛔ 不迁移写盘（读操作零副作用）。

写入策略：**每次变更立即落盘** + **原子写**（同目录临时文件 + ``os.replace``）+
线程锁（并发请求下不会读到半个文件，也不会丢更新）。
"""

from __future__ import annotations

import json
import os
import shutil
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic.alias_generators import to_camel

# 复盘 M1/M2：时间戳与原子写归一 fsatomic 单点（保留私有别名，调用点零改动）
from app.core.fsatomic import atomic_write_text as _atomic_write_text
from app.core.fsatomic import utc_now_iso as _utc_now_iso

# ---------------------------------------------------------------------------
# 路径与命名口径
# ---------------------------------------------------------------------------

#: 数据目录注入环境变量（测试 / 生产注入；未设时回落 dev 默认值）
DATA_DIR_ENV_VAR: Final[str] = "CURTAIN_DATA_DIR"

#: ``backend/`` 目录（本文件位于 ``backend/app/core/`` 下）
_BACKEND_DIR: Final[Path] = Path(__file__).resolve().parents[2]

#: dev 态默认数据目录（``.gitignore`` 已忽略；不进仓库）
DEFAULT_DATA_DIR: Final[Path] = _BACKEND_DIR / ".userdata"

#: 随包资源根注入环境变量（测试注入 / 生产态钩子；⛔ 生产态接线归 Day 9，见
#: :func:`resolve_resources_root`）
RESOURCES_DIR_ENV_VAR: Final[str] = "CURTAIN_RESOURCES_DIR"

#: 随包资源目录名（``<仓库根>/resources``，架构文档 §三 仓库结构）
RESOURCES_DIRNAME: Final[str] = "resources"

#: 随包全局语料目录名（GPL 语料隔离区 ``resources/corpus-gpl``）
CORPUS_GPL_DIRNAME: Final[str] = "corpus-gpl"

#: dev 态探测随包资源根的向上层数上限（``backend`` → 仓库根 → …）
RESOURCES_PROBE_LEVELS: Final[int] = 6

#: 全局配置文件（用户数据目录根；PRD §1.6「全局数据不进档案」）
CONFIG_FILENAME: Final[str] = "config.json"

#: 模组档案根目录名（``<data_dir>/save/<档案名>/``）
SAVE_DIRNAME: Final[str] = "save"

#: 档案元数据文件名
PROFILE_META_FILENAME: Final[str] = "meta.json"

#: 档案名长度上限（按去首尾空格后的字符数计）
PROFILE_NAME_MAX_LENGTH: Final[int] = 50

#: Windows 非法文件名字符（档案文件夹需跨平台可迁移，PRD §1.6）
_ILLEGAL_NAME_CHARS: Final[frozenset[str]] = frozenset('<>:"/\\|?*')

#: 分页面端点：play / prepare；D6R4 J7 新增 NPC 对话独立端点 npc。
PAGE_NAMES: Final[tuple[str, ...]] = ("play", "prepare", "npc")

#: 预制默认端点（PRD §1.5：默认 DeepSeek + deepseek-flash）
DEFAULT_BASE_URL: Final[str] = "https://api.deepseek.com"
DEFAULT_MODEL: Final[str] = "deepseek-flash"

#: 单次回复长度上限的默认档（PRD v2.10）：主控台 / NPC 对话窗口各一把滑杆
DEFAULT_CONSOLE_MAX_TOKENS: Final[int] = 12_288
DEFAULT_NPC_MAX_TOKENS: Final[int] = 8_192

#: 长度上限的合法区间上界（PRD v2.10；``None`` 单独表示「不限制」，不占区间）
MAX_TOKENS_LIMIT: Final[int] = 1_000_000

#: 长度上限的合法区间下界（至少能产出正文）
MIN_TOKENS_LIMIT: Final[int] = 1

#: 统一模型口径：Python 侧 snake_case，对外 / 落盘 camelCase（架构文档 §2.2 契约命名）
_MODEL_CONFIG = ConfigDict(
    alias_generator=to_camel,
    populate_by_name=True,
    extra="forbid",
)

LlmMode = Literal["global", "per_page"]
"""LLM 配置模式：全局一套 / 分页面各一套（PRD F-01-4）。"""

ArchivePolicy = Literal["auto", "ask", "never"]
"""一键 NPC 会话归档策略（PRD §7.4）：A 自动 / B 询问 / C 不归档。"""

NpcPortraitStyle = Literal["official", "oil"]


# ---------------------------------------------------------------------------
# 错误类型（⛔ 不含 HTTP 语义：状态码与 error_code 由 api 层映射）
# ---------------------------------------------------------------------------


class ConfigError(Exception):
    """配置 / 档案类错误基类。"""


class ConfigCorruptError(ConfigError):
    """配置文件存在但不可解析。

    ⛔ 不做静默回退：读失败就明说，由调用方决定怎么报（架构文档 §4.2「不做静默回退」）。
    异常消息只带**字段路径与失败次数**，不回显文件内容 / 输入值（API Key 红线）。
    """


class ProfileNameInvalidError(ConfigError):
    """档案名不合法（空 / 超长 / 含非法字符 / 以点号结尾）。"""


class ProfileExistsError(ConfigError):
    """档案已存在（判重按大小写不敏感：Windows 文件系统不区分大小写）。"""

    def __init__(self, name: str) -> None:
        super().__init__(f"档案已存在：{name}")
        self.name = name


class ProfileNotFoundError(ConfigError):
    """目标档案不存在（切换 active_profile 时）。"""

    def __init__(self, name: str) -> None:
        super().__init__(f"档案不存在：{name}")
        self.name = name


class ProfileRequiredError(ConfigError):
    """没有可用的激活模组档案（``active_profile`` 为空，或激活档案已不存在）。

    由 :func:`require_active_profile` 抛出；api 层映射为 HTTP **409**
    （``errorCode="PROFILE_REQUIRED"``，架构文档 §4.6）。
    """


class ProfileBusyError(ConfigError):
    """档案目录文件被占用，无法删除（Windows 文件锁；复盘 D4-S2）。

    ``shutil.rmtree`` 在并发读者持有文件句柄时（模组库短连接 busy_timeout 最长
    5 秒）抛 ``PermissionError``。api 层映射 HTTP **409**（``errorCode=
    "PROFILE_BUSY"``，与「有进行中任务」同码同状态：都是「暂时不能删，稍后重试」，
    ⛔ 不漏框架裸 500）。
    """


# ---------------------------------------------------------------------------
# 校验小工具
# ---------------------------------------------------------------------------


def _format_validation_locations(exc: ValidationError) -> str:
    """把校验失败压缩成「字段路径」清单（⛔ 绝不带输入值 = 不带 API Key 明文）。"""
    locations = [
        ".".join(str(part) for part in error.get("loc", ())) or "<root>"
        for error in exc.errors()
    ]
    return "、".join(locations)


def _normalize_endpoint_text(value: str, field_label: str, *, require_url_scheme: bool) -> str:
    """端点文本字段的通用规范化：去首尾空格 + 非空校验（可选 http(s) 前缀校验）。"""
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{field_label} 不能为空")
    if require_url_scheme and not normalized.startswith(("http://", "https://")):
        raise ValueError(f"{field_label} 必须以 http:// 或 https:// 开头")
    return normalized


def _normalize_api_key(value: str | None) -> str | None:
    """API Key 规范化：``None`` / 空白串统一视为「未配置」，避免空串语义歧义。"""
    if value is None:
        return None
    return None if not value.strip() else value


def _validate_max_tokens(value: int | None) -> int | None:
    """校验单次回复长度上限。

    ``None`` = **不限制**（合法语义本身，PRD v2.10：滑到最右档 ⇔ 不向上游发送
    ``max_tokens`` 字段）——⛔ 不是「回默认」，也⛔ 不是「清除」。
    ``int`` 时须落在 :data:`MIN_TOKENS_LIMIT` ~ :data:`MAX_TOKENS_LIMIT`（防离谱值）。

    Raises:
        ValueError: 取值越界（消息只给区间，不回显输入值）。
    """
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("单次回复长度上限必须是整数或 null（null = 不限制）")
    if not MIN_TOKENS_LIMIT <= value <= MAX_TOKENS_LIMIT:
        raise ValueError(
            f"单次回复长度上限须在 {MIN_TOKENS_LIMIT}~{MAX_TOKENS_LIMIT} 之间（或 null = 不限制）"
        )
    return value


def _check_page_names(pages: dict[str, object] | None) -> None:
    """页面键白名单校验（第一期仅 play / prepare）。

    ⛔ 错误消息只列合法页面，不回显收到的键名（不把用户输入回灌进响应）。
    """
    if pages is None:
        return
    if set(pages) - set(PAGE_NAMES):
        raise ValueError("pages 仅支持 play / prepare（第一期页面集）")


# ---------------------------------------------------------------------------
# 持久化模型（落 ``<data_dir>/config.json``）
# ---------------------------------------------------------------------------


class LlmEndpointConfig(BaseModel):
    """单套 LLM 端点配置（OpenAI 兼容；全局或某个页面各一份）。"""

    model_config = _MODEL_CONFIG

    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    api_key: str | None = None
    reasoning_model: bool | None = None

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        return _normalize_endpoint_text(value, "baseUrl", require_url_scheme=True)

    @field_validator("model")
    @classmethod
    def _validate_model(cls, value: str) -> str:
        return _normalize_endpoint_text(value, "model", require_url_scheme=False)

    @field_validator("api_key")
    @classmethod
    def _validate_api_key(cls, value: str | None) -> str | None:
        return _normalize_api_key(value)


class LlmConfig(BaseModel):
    """双模式 LLM 配置（PRD F-01-4）。

    ``global_`` 对应 JSON 字段 ``global``（Python 关键字避让）。
    ⚠️ Pydantic 2.13 的 ``to_camel("global_")`` 会原样返回 ``global_``，因此这里
    **显式**声明 ``alias="global"``，保证契约字段名正是 ``llm.global``。
    """

    model_config = _MODEL_CONFIG

    mode: LlmMode = "global"
    global_: LlmEndpointConfig = Field(
        default_factory=LlmEndpointConfig,
        alias="global",
        serialization_alias="global",
    )
    pages: dict[str, LlmEndpointConfig | None] = Field(
        default_factory=lambda: {name: None for name in PAGE_NAMES}
    )

    @field_validator("pages")
    @classmethod
    def _validate_pages(
        cls, value: dict[str, LlmEndpointConfig | None]
    ) -> dict[str, LlmEndpointConfig | None]:
        _check_page_names(value)
        return value

    @model_validator(mode="after")
    def _fill_missing_pages(self) -> LlmConfig:
        """补齐缺失的页面键：手改过的 config.json 缺 ``play`` / ``prepare`` 时，
        公开契约依然稳定给出两个键（值 None = 该页未配置）。"""
        if all(name in self.pages for name in PAGE_NAMES):
            return self
        return self.model_copy(
            update={"pages": {name: self.pages.get(name) for name in PAGE_NAMES}}
        )


class GenerationConfig(BaseModel):
    """生成参数（PRD v2.10「单次回复长度上限」）。

    两把滑杆各自独立（均无秘密，公开契约原样透出）：

    - ``console_max_tokens``：主控台对话生成上限——**本轮（R3）已被 chat 任务消费**
      （``POST /api/tasks`` 的 chat kind 读它当 ``max_tokens``）；
    - ``npc_max_tokens``：NPC 对话窗口上限（全体 NPC 全局生效）——本轮仅**持久化 + UI**，
      由 M4 的 NPC 对话生成消费。

    ``None`` = **不限制**（实现语义：不向上游发送 ``max_tokens`` 字段）。
    ⛔ 内部工具性调用（知识归档 / 记忆点 / 模组解析）按场景预设，不受本段影响。
    """

    model_config = _MODEL_CONFIG

    console_max_tokens: int | None = DEFAULT_CONSOLE_MAX_TOKENS
    npc_max_tokens: int | None = DEFAULT_NPC_MAX_TOKENS

    @field_validator("console_max_tokens", "npc_max_tokens")
    @classmethod
    def _validate_limits(cls, value: int | None) -> int | None:
        return _validate_max_tokens(value)


# D8R2 r2（2026-10-18 裁定）：A5 RRF 分数不分离，改用 Top-K 双通道命中数。
# 六条库内均有 fts+vec，四条库外中三条无双通道；接受撞词的精度上限。
DEFAULT_AUDIO_MIN_HYBRID_HITS: Final[int] = 1


class AppConfig(BaseModel):
    """全局用户配置（PRD §1.6「全局数据」：API 配置 + 生成参数 + 归档策略 + 当前档案）。"""

    model_config = _MODEL_CONFIG

    llm: LlmConfig = Field(default_factory=LlmConfig)
    generation: GenerationConfig = Field(default_factory=GenerationConfig)
    archive_policy: ArchivePolicy = "never"
    active_profile: str | None = None
    show_original_module_name: bool = Field(default=True, strict=True)
    memory_points_enabled: bool = Field(default=False, strict=True)
    npc_portrait_style: NpcPortraitStyle = "official"
    audio_min_hybrid_hits: int = Field(
        default=DEFAULT_AUDIO_MIN_HYBRID_HITS, ge=0, le=10, strict=True,
    )


# ---------------------------------------------------------------------------
# 对外（脱敏）模型：明文 Key 只到这一步为止
# ---------------------------------------------------------------------------


class PublicLlmEndpointConfig(BaseModel):
    """脱敏端点配置：``api_key`` → ``has_api_key``（对齐前端 settings.ts ``LlmConfig``）。"""

    model_config = _MODEL_CONFIG

    base_url: str
    model: str
    has_api_key: bool
    reasoning_model: bool | None = None

    @classmethod
    def from_private(cls, endpoint: LlmEndpointConfig) -> PublicLlmEndpointConfig:
        """由私有配置投影出脱敏配置（唯一允许的转换方向：私有 → 公开）。"""
        return cls(
            base_url=endpoint.base_url,
            model=endpoint.model,
            has_api_key=endpoint.api_key is not None,
            reasoning_model=endpoint.reasoning_model,
        )


class PublicLlmConfig(BaseModel):
    """脱敏的双模式 LLM 配置。"""

    model_config = _MODEL_CONFIG

    mode: LlmMode
    global_: PublicLlmEndpointConfig = Field(alias="global", serialization_alias="global")
    pages: dict[str, PublicLlmEndpointConfig | None]

    @classmethod
    def from_private(cls, llm: LlmConfig) -> PublicLlmConfig:
        """由私有配置投影出脱敏配置。"""
        return cls(
            mode=llm.mode,
            global_=PublicLlmEndpointConfig.from_private(llm.global_),
            pages={
                name: (
                    PublicLlmEndpointConfig.from_private(endpoint)
                    if endpoint is not None
                    else None
                )
                for name, endpoint in llm.pages.items()
            },
        )


class PublicAppConfig(BaseModel):
    """脱敏的全局配置（``GET /api/system/config`` 的响应契约）。"""

    model_config = _MODEL_CONFIG

    llm: PublicLlmConfig
    generation: GenerationConfig
    archive_policy: ArchivePolicy
    active_profile: str | None
    show_original_module_name: bool
    memory_points_enabled: bool
    npc_portrait_style: NpcPortraitStyle
    # 保持旧版默认响应；显式设置或持久化后公开，无写入副作用。
    audio_min_hybrid_hits: int | None = Field(default=None, exclude_if=lambda value: value is None)

    @classmethod
    def from_private(cls, config: AppConfig) -> PublicAppConfig:
        """由私有配置投影出脱敏配置。"""
        return cls(
            llm=PublicLlmConfig.from_private(config.llm),
            # generation 无秘密字段，原样透出（同样给一份副本，避免公私两侧共享同一实例）
            generation=config.generation.model_copy(),
            archive_policy=config.archive_policy,
            active_profile=config.active_profile,
            show_original_module_name=config.show_original_module_name,
            memory_points_enabled=config.memory_points_enabled,
            npc_portrait_style=config.npc_portrait_style,
            audio_min_hybrid_hits=(config.audio_min_hybrid_hits
                                   if "audio_min_hybrid_hits" in config.model_fields_set else None),
        )


class ProfileInfo(BaseModel):
    """模组档案列表项（``save/<档案名>/meta.json`` 的对外投影）。"""

    model_config = _MODEL_CONFIG

    name: str
    created_at: str
    is_active: bool


# ---------------------------------------------------------------------------
# 部分更新（patch）模型：省略=不变 / null（仅 apiKey）=清除
# ---------------------------------------------------------------------------


class LlmEndpointPatch(BaseModel):
    """端点配置的部分更新。

    - 字段**省略** = 保持不变（调用方用 ``model_dump(exclude_unset=True)`` 判定）；
    - ``apiKey: null`` / ``apiKey: ""`` = 清除 Key；非空字符串 = 写入；
    - ``baseUrl`` / ``model`` ⛔ 不支持 null（存储模型里它们是必填）。
    """

    model_config = _MODEL_CONFIG

    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    reasoning_model: bool | None = None

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_endpoint_text(value, "baseUrl", require_url_scheme=True)

    @field_validator("model")
    @classmethod
    def _validate_model(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_endpoint_text(value, "model", require_url_scheme=False)

    @field_validator("api_key")
    @classmethod
    def _validate_api_key(cls, value: str | None) -> str | None:
        return _normalize_api_key(value)

    @model_validator(mode="after")
    def _reject_explicit_null_for_required_fields(self) -> LlmEndpointPatch:
        for field_name in ("base_url", "model"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} 不支持 null（只有 apiKey 可清除）")
        return self


class LlmConfigPatch(BaseModel):
    """双模式 LLM 配置的部分更新（``pages`` 逐页按「传了才改」合并）。"""

    model_config = _MODEL_CONFIG

    mode: LlmMode | None = None
    global_: LlmEndpointPatch | None = Field(
        default=None,
        alias="global",
        serialization_alias="global",
    )
    pages: dict[str, LlmEndpointPatch | None] | None = None

    @field_validator("pages")
    @classmethod
    def _validate_pages(
        cls, value: dict[str, LlmEndpointPatch | None] | None
    ) -> dict[str, LlmEndpointPatch | None] | None:
        _check_page_names(value)
        return value


class GenerationPatch(BaseModel):
    """生成参数的部分更新（PRD v2.10；三态语义见模块 docstring 与 :func:`patch_config`）。

    - 字段**省略** = 保持不变（调用方用 ``model_fields_set`` / ``exclude_unset`` 判定）；
    - 字段**显式 ``null``** = 设为「不限制」（**合法语义**，不是清除）；
    - ``int`` = 覆盖为具体上限（须落在 :data:`MIN_TOKENS_LIMIT` ~ :data:`MAX_TOKENS_LIMIT`）。

    ⚠️ 与 :class:`LlmEndpointPatch` 的 ``baseUrl`` 不同（那里 null 非法），因此这里的
    「省略 vs 显式 null」必须靠 ``model_fields_set`` 区分，不能靠「值是否 None」。
    """

    model_config = _MODEL_CONFIG

    console_max_tokens: int | None = None
    npc_max_tokens: int | None = None

    @field_validator("console_max_tokens", "npc_max_tokens")
    @classmethod
    def _validate_limits(cls, value: int | None) -> int | None:
        return _validate_max_tokens(value)


class AppConfigPatch(BaseModel):
    """``PUT /api/system/config`` 的请求体：全部字段可选，传了才改。

    ``activeProfile`` 故意不在此模型里：切档案只走 ``POST /api/system/profiles/active``
    单入口，避免两条写路径互相覆盖。
    """

    model_config = _MODEL_CONFIG

    llm: LlmConfigPatch | None = None
    generation: GenerationPatch | None = None
    audio_min_hybrid_hits: int | None = Field(default=None, ge=0, le=10, strict=True)
    archive_policy: ArchivePolicy | None = None
    show_original_module_name: bool | None = Field(default=None, strict=True)
    memory_points_enabled: bool | None = Field(default=None, strict=True)
    npc_portrait_style: NpcPortraitStyle | None = None

    @model_validator(mode="after")
    def _reject_null_settings(self) -> AppConfigPatch:
        if "memory_points_enabled" in self.model_fields_set and self.memory_points_enabled is None:
            raise ValueError("memoryPointsEnabled 不支持 null")
        if "show_original_module_name" in self.model_fields_set and self.show_original_module_name is None:
            raise ValueError("showOriginalModuleName 不支持 null")
        if "audio_min_hybrid_hits" in self.model_fields_set and self.audio_min_hybrid_hits is None:
            raise ValueError("audioMinHybridHits 不支持 null")
        if "npc_portrait_style" in self.model_fields_set and self.npc_portrait_style is None:
            raise ValueError("npcPortraitStyle 不支持 null")
        return self


# ---------------------------------------------------------------------------
# 路径解析
# ---------------------------------------------------------------------------

#: 进程内读写锁（配置与档案操作串行化；``RLock`` 允许同线程嵌套调用）
_LOCK: Final[threading.RLock] = threading.RLock()


def get_data_dir() -> Path:
    """返回用户数据目录（运行时生成，不进仓库）。

    解析链：``CURTAIN_DATA_DIR`` 环境变量优先（测试注入 ``tmp_path``；生产态由 Tauri
    壳注入）→ 未设时回落 dev 默认 ``backend/.userdata/``。
    ⛔ 只算路径、不建目录（读操作零副作用，避免污染仓库）。
    """
    injected = os.environ.get(DATA_DIR_ENV_VAR)
    if injected is not None and injected.strip():
        return Path(injected.strip())
    return DEFAULT_DATA_DIR


def resolve_resources_root() -> Path:
    """返回**随包资源根**（内含 ``corpus-gpl/`` / ``audio-library/`` / ``asr-models/``）。

    解析链（监督方拍板，架构文档 §4.3「全局库落位口径」）：

    1. 环境变量 ``CURTAIN_RESOURCES_DIR`` 优先——测试注入 / 生产态钩子；
    2. dev 态回落：从 ``backend`` 包位置**向上探测**含 ``resources/corpus-gpl`` 的
       仓库根，返回其 ``resources/`` 目录；
    3. 探测不到时返回 ``<backend 的上级>/resources``（⛔ 不报错、⛔ 不建目录）：路径
       缺失由调用方按各自契约显式处理（检索面 → 500 ``CORPUS_NOT_FOUND``）。

    ⛔ 只算路径、不建目录、不做存在性断言（读操作零副作用）。
    ⚠️ 生产态（安装目录相对路径）接线归 Day 9/10 打包轮；本轮只保证 env 钩子可用。

    Returns:
        随包资源根目录（可能不存在，见上方第 3 条）。
    """
    injected = os.environ.get(RESOURCES_DIR_ENV_VAR)
    if injected is not None and injected.strip():
        return Path(injected.strip())
    candidate = _BACKEND_DIR
    for _ in range(RESOURCES_PROBE_LEVELS):
        candidate = candidate.parent
        probe = candidate / RESOURCES_DIRNAME
        if (probe / CORPUS_GPL_DIRNAME).is_dir():
            return probe
    return _BACKEND_DIR.parent / RESOURCES_DIRNAME


def get_config_path() -> Path:
    """返回全局配置文件路径（``<data_dir>/config.json``）。"""
    return get_data_dir() / CONFIG_FILENAME


def get_save_dir() -> Path:
    """返回模组档案根目录（``<data_dir>/save``）。"""
    return get_data_dir() / SAVE_DIRNAME


def _validate_path_part(part: str) -> str:
    """校验档案内路径片段（防路径穿越：⛔ 分隔符 / ``..`` / 盘符冒号）。"""
    if not isinstance(part, str) or not part:
        raise ProfileNameInvalidError("档案内路径片段不能为空")
    if part in (".", ".."):
        raise ProfileNameInvalidError("档案内路径片段不能是 . 或 ..")
    if any(char in _ILLEGAL_NAME_CHARS for char in part) or any(
        ord(char) < 32 for char in part
    ):
        raise ProfileNameInvalidError('档案内路径片段不能包含 < > : " / \\ | ? * 等字符')
    return part


def resolve_profile_path(profile_name: str, *parts: str) -> Path:
    """解析档案内的子路径：``<data_dir>/save/<档案名>/<parts...>``。

    供后续模块把档案内数据（模组知识库、总控台 session、NPC 信息包、战斗配置等）
    实时落盘到对应文件夹（PRD §1.6）。**纯路径计算**：⛔ 不建目录、不读写盘、
    不要求档案已存在。

    Args:
        profile_name: 档案名（规则同 :func:`validate_profile_name`）。
        *parts: 档案内的相对路径片段（如 ``"npc", "cards.json"``）。

    Returns:
        绝对路径；二次防线保证结果始终落在 ``save/`` 目录内。

    Raises:
        ProfileNameInvalidError: 档案名或路径片段不合法（含路径穿越尝试）。
    """
    normalized = validate_profile_name(profile_name)
    save_dir = os.path.abspath(get_save_dir())
    candidate = os.path.abspath(
        os.path.join(save_dir, normalized, *[_validate_path_part(part) for part in parts])
    )
    if os.path.commonpath([save_dir, candidate]) != save_dir:
        raise ProfileNameInvalidError("档案路径解析越界（结果不在 save/ 目录内）")
    return Path(candidate)


# ---------------------------------------------------------------------------
# 配置读写
# ---------------------------------------------------------------------------


def _validate_app_config(data: dict[str, object]) -> AppConfig:
    """按模型校验一份配置字典；失败抛 :class:`ConfigCorruptError`（⛔ 不回显输入值）。"""
    try:
        return AppConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigCorruptError(
            f"配置结构不合法（{exc.error_count()} 处失败：{_format_validation_locations(exc)}）"
        ) from None


def load_config() -> AppConfig:
    """读取全局配置；文件不存在时返回**默认配置**（不落盘、零副作用）。

    Raises:
        ConfigCorruptError: 文件存在但不可解析（⛔ 不做静默回退）。
    """
    with _LOCK:
        path = get_config_path()
        if not path.exists():
            return AppConfig()
        text = path.read_text(encoding="utf-8")
        try:
            return AppConfig.model_validate_json(text)
        except ValidationError as exc:
            raise ConfigCorruptError(
                f"配置文件不合法（{exc.error_count()} 处失败："
                f"{_format_validation_locations(exc)}）：{path}"
            ) from None


def save_config(config: AppConfig) -> None:
    """立即原子落盘整份配置（camelCase；明文 Key 允许写盘，仅限本文件）。"""
    payload = (
        json.dumps(
            config.model_dump(mode="json", by_alias=True),
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    )
    with _LOCK:
        _atomic_write_text(get_config_path(), payload)


def get_public_config() -> PublicAppConfig:
    """返回脱敏配置（明文 Key 在此止步：对外只有 ``hasApiKey`` 布尔值）。"""
    with _LOCK:
        return PublicAppConfig.from_private(load_config())


def patch_config(patch: AppConfigPatch) -> AppConfig:
    """应用部分更新并**立即落盘**，返回更新后的完整私有配置。

    语义（PRD F-01-4 + 本轮口径）：

    - 字段省略 = 不变；``apiKey: null`` / ``""`` = 清除；非空字符串 = 覆盖；
    - ``llm.global`` / ``llm.pages.<页>`` 均为逐字段合并；
      新建某页配置时以**全局端点配置**为初值（避免半配置状态）；
      ``pages.<页>: null`` = 清空该页配置；
    - ``generation`` 三态（PRD v2.10，⚠️ 与 ``apiKey`` 语义不同）：
      省略 = 不变 / **显式 null = 不限制** / int = 覆盖为具体上限；
      判据是 :class:`GenerationPatch` 的 ``model_fields_set``（``exclude_unset`` 已把它
      压成「只含显式传过的键」的 dict），因此「显式 null」与「省略」不会混为一谈；
    - ``archivePolicy`` 按 PRD §7.4 三选一。

    Raises:
        ConfigCorruptError: 磁盘既有配置损坏，或合并结果不合法。
    """
    with _LOCK:
        current = load_config()
        data: dict[str, object] = current.model_dump()  # snake_case；含明文 Key（仅进程内）
        changes = patch.model_dump(exclude_unset=True)

        if "memory_points_enabled" in changes:
            data["memory_points_enabled"] = changes["memory_points_enabled"]

        if "show_original_module_name" in changes:
            data["show_original_module_name"] = changes["show_original_module_name"]
        if "npc_portrait_style" in changes:
            data["npc_portrait_style"] = changes["npc_portrait_style"]

        if "audio_min_hybrid_hits" in changes:
            data["audio_min_hybrid_hits"] = changes["audio_min_hybrid_hits"]

        if "archive_policy" in changes:
            data["archive_policy"] = changes["archive_policy"]

        generation_changes = changes.get("generation")
        if isinstance(generation_changes, dict):
            # 键只含「显式传过」的字段；值为 None 即「显式 null = 不限制」，直接覆盖
            generation_data = dict(data["generation"])  # type: ignore[arg-type]
            generation_data.update(generation_changes)
            data["generation"] = generation_data

        llm_changes = changes.get("llm")
        if isinstance(llm_changes, dict):
            llm_data = dict(data["llm"])  # type: ignore[arg-type]
            if "mode" in llm_changes:
                llm_data["mode"] = llm_changes["mode"]
            global_change = llm_changes.get("global_")
            if isinstance(global_change, dict):
                if {"base_url", "model", "api_key"}.intersection(global_change):
                    global_change["reasoning_model"] = None
                llm_data["global_"] = {**llm_data["global_"], **global_change}  # type: ignore[dict-item]
            pages_change = llm_changes.get("pages")
            if isinstance(pages_change, dict):
                pages = dict(llm_data["pages"])  # type: ignore[arg-type]
                for page_name, page_change in pages_change.items():
                    if page_change is None:
                        pages[page_name] = None
                        continue
                    base = pages.get(page_name) or dict(llm_data["global_"])  # type: ignore[arg-type]
                    if {"base_url", "model", "api_key"}.intersection(page_change):
                        page_change["reasoning_model"] = None
                    pages[page_name] = {**base, **page_change}
                llm_data["pages"] = pages
            data["llm"] = llm_data

        updated = _validate_app_config(data)
        save_config(updated)
        return updated


def set_reasoning_model(
    page: str, value: bool | None, *, endpoint: LlmEndpointConfig,
) -> bool:
    """锁内原子写检测结果；快照不匹配则拒绝旧请求覆盖已修改的端点。"""
    if page not in ("global", *PAGE_NAMES):
        raise ValueError("unknown endpoint page")
    with _LOCK:
        current = load_config()
        target = (current.llm.global_ if page == "global" or current.llm.mode == "global"
                  else current.llm.pages.get(page))
        if target is None or any(
            getattr(target, name) != getattr(endpoint, name)
            for name in ("base_url", "model", "api_key")
        ):
            return False
        target.reasoning_model = value
        save_config(current)
        return True


def resolve_endpoint_config(
    page: str = "play", *, app_config: AppConfig | None = None,
) -> LlmEndpointConfig | None:
    """按双模式规则取出某页面应使用的端点配置（含明文 Key，仅限后端内部使用）。

    - ``mode == "global"``：返回全局配置（永远存在）；
    - ``mode == "per_page"``：返回该页面自己的配置；**未配置则返回 ``None``**——
      ⛔ 绝不静默回退到全局配置（架构文档 §4.2：API 未配置就明说，由 LLMClient 报错）。

    Args:
        page: 页面标识（第一期 ``play`` / ``prepare``）。
        app_config: 调用方已读取的配置快照。

    Raises:
        ValueError: 页面标识不在第一期页面集内。
    """
    if page not in PAGE_NAMES:
        raise ValueError(f"未知页面：{page}（第一期仅 {' / '.join(PAGE_NAMES)}）")
    config = app_config if app_config is not None else load_config()
    if config.llm.mode == "global":
        return config.llm.global_
    return config.llm.pages.get(page)


# ---------------------------------------------------------------------------
# 模组档案（save/ 目录规范，PRD §1.6）
# ---------------------------------------------------------------------------


def validate_profile_name(name: str) -> str:
    """校验并规范化档案名，返回去掉首尾空格后的名字。

    规则（PRD §1.6 + 任务口径）：非空、去首尾空格后长度 1~50、不含 Windows 非法字符
    ``< > : " / \\ | ? *``、不含控制字符、不以点号结尾（Windows 会丢弃尾部点号）。
    ⛔ 判重（大小写不敏感）不在此函数里，见 :func:`create_profile`。

    Raises:
        ProfileNameInvalidError: 档案名不合法（消息只说明原因，不回显原文）。
    """
    if not isinstance(name, str):
        raise ProfileNameInvalidError("档案名必须是字符串")
    normalized = name.strip()
    if not normalized:
        raise ProfileNameInvalidError("档案名不能为空")
    if len(normalized) > PROFILE_NAME_MAX_LENGTH:
        raise ProfileNameInvalidError(f"档案名最长 {PROFILE_NAME_MAX_LENGTH} 个字符")
    if any(char in _ILLEGAL_NAME_CHARS for char in normalized):
        raise ProfileNameInvalidError('档案名不能包含 < > : " / \\ | ? * 等字符')
    if any(ord(char) < 32 for char in normalized):
        raise ProfileNameInvalidError("档案名不能包含控制字符")
    if normalized.endswith("."):
        raise ProfileNameInvalidError("档案名不能以点号结尾")
    return normalized


def _read_profile_meta(profile_dir: Path) -> tuple[str, str] | None:
    """读取并校验 ``<档案目录>/meta.json``；不合法（缺失 / 损坏 / 名字非法）返回 ``None``。"""
    meta_path = profile_dir / PROFILE_META_FILENAME
    if not meta_path.is_file():
        return None
    try:
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    name = raw.get("name")
    created_at = raw.get("created_at")
    if not isinstance(name, str) or not isinstance(created_at, str) or not created_at:
        return None
    try:
        normalized = validate_profile_name(name)
    except ProfileNameInvalidError:
        return None
    return normalized, created_at


def _existing_profile_names(save_dir: Path) -> set[str]:
    """扫描已占用档案名（目录名 + 合法 meta 名，统一 casefold 判重）。"""
    names: set[str] = set()
    if not save_dir.is_dir():
        return names
    for child in save_dir.iterdir():
        if not child.is_dir():
            continue
        names.add(child.name.casefold())
        meta = _read_profile_meta(child)
        if meta is not None:
            names.add(meta[0].casefold())
    return names


def list_profiles() -> list[ProfileInfo]:
    """列出 ``save/`` 下所有合法档案（含 ``is_active``），按 ``created_at`` 升序。

    只认「目录 + 合法 ``meta.json``」；损坏 meta / 无 meta 的目录按非档案跳过
    （用户可能手工往 save/ 里放过东西，不能被当成档案）。
    """
    with _LOCK:
        active = (load_config().active_profile or "").casefold()
        save_dir = get_save_dir()
        if not save_dir.is_dir():
            return []
        profiles: list[ProfileInfo] = []
        for child in save_dir.iterdir():
            if not child.is_dir():
                continue
            meta = _read_profile_meta(child)
            if meta is None:
                continue
            name, created_at = meta
            profiles.append(
                ProfileInfo(
                    name=name,
                    created_at=created_at,
                    is_active=name.casefold() == active,
                )
            )
        profiles.sort(key=lambda info: (info.created_at, info.name.casefold()))
        return profiles


def create_profile(name: str) -> ProfileInfo:
    """新建模组档案：``save/<档案名>/`` + ``meta.json``（PRD §1.6「创建」）。

    同一模组的多个档案（重开团）天然并存 = 两个不同名字的目录；新建档案**不自动激活**，
    切换走 :func:`set_active_profile`。

    Raises:
        ProfileNameInvalidError: 档案名不合法。
        ProfileExistsError: 重名（大小写不敏感）。
    """
    normalized = validate_profile_name(name)
    with _LOCK:
        save_dir = get_save_dir()
        profile_dir = save_dir / normalized
        if normalized.casefold() in _existing_profile_names(save_dir) or profile_dir.exists():
            # 复盘 D4-S5：目录存在但无合法 meta = 残留目录（删除失败留下的半截 /
            # 外部进程在删除后重建）——档案列表看不见它、判重却占着名字。
            # 给显式清理指引；⛔ 不静默接管删除（目录里可能是用户手工放的东西）。
            if profile_dir.is_dir() and _read_profile_meta(profile_dir) is None:
                raise ProfileExistsError(
                    f"{normalized}（残留目录：save/{normalized}/ 不是合法档案，"
                    "请手动删除该目录后重试）"
                )
            raise ProfileExistsError(normalized)
        profile_dir.mkdir(parents=True, exist_ok=True)
        created_at = _utc_now_iso()
        _atomic_write_text(
            profile_dir / PROFILE_META_FILENAME,
            json.dumps(
                {"name": normalized, "created_at": created_at},
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
        )
        active = (load_config().active_profile or "").casefold()
        return ProfileInfo(
            name=normalized,
            created_at=created_at,
            is_active=normalized.casefold() == active,
        )


def set_active_profile(name: str) -> AppConfig:
    """切换当前档案（写 ``active_profile`` 并立即落盘）。

    名字按大小写不敏感匹配，命中后写入 meta 里的**规范名字**（用户手打大小写也能切）。

    Raises:
        ProfileNotFoundError: 目标档案不存在（列表里没有合法 meta）。
    """
    wanted = str(name).strip().casefold()
    with _LOCK:
        match = next((info for info in list_profiles() if info.name.casefold() == wanted), None)
        if match is None:
            raise ProfileNotFoundError(str(name).strip())
        current = load_config()
        updated = _validate_app_config({**current.model_dump(), "active_profile": match.name})
        save_config(updated)
        return updated


def resolve_profile_name(name: str) -> str:
    """按大小写不敏感匹配返回档案**规范名**（只解析，不改配置、不删目录）。

    Raises:
        ProfileNotFoundError: 名字为空 / 结构非法 / 没有合法 meta 档案命中。
    """
    if not isinstance(name, str):
        raise ProfileNotFoundError(str(name))
    wanted = name.strip().casefold()
    if not wanted:
        raise ProfileNotFoundError(str(name).strip())
    try:
        validate_profile_name(name)
    except ProfileNameInvalidError as exc:
        raise ProfileNotFoundError(str(name).strip()) from exc
    with _LOCK:
        match = next((info for info in list_profiles() if info.name.casefold() == wanted), None)
        if match is None:
            raise ProfileNotFoundError(str(name).strip())
        return match.name


def delete_profile(name: str) -> AppConfig:
    """物理删除档案并返回更新后的配置（PRD v2.13 删除定案）。

    - 名字大小写不敏感匹配 → 删 meta 的规范名目录；
    - 目录解析必须经 :func:`resolve_profile_path`（与 ``set_active_profile`` 同口径），
      ⛔ 不裸拼路径；
    - 删除当前激活档案 → ``active_profile`` 置 ``None`` 并立即持久化，⛔ 不自动改指；
    - 不存在 / 非法名 / 路径穿越尝试一律 :class:`ProfileNotFoundError`（api 层 404）。

    Raises:
        ProfileNotFoundError: 目标档案不存在 / 路径解析越界。
        ProfileBusyError: 目录文件被并发读者锁定（Windows；api 层 409 PROFILE_BUSY）。
    """
    canonical = resolve_profile_name(name)
    with _LOCK:
        # 复盘 D4-C8：与 resolve_profile_path 统一 os.path.abspath 口径（⛔ 不混用
        # Path.resolve()）——resolve 会展开 junction/symlink，数据目录含链接时
        # 会把合法删除误判为越界。
        save_dir = Path(os.path.abspath(get_save_dir()))
        profile_dir = resolve_profile_path(canonical)
        if profile_dir.parent != save_dir or profile_dir.is_symlink():
            raise ProfileNotFoundError(str(name).strip())
        if not profile_dir.is_dir():
            raise ProfileNotFoundError(str(name).strip())
        try:
            shutil.rmtree(profile_dir)
        except OSError as exc:
            # 复盘 D4-S2：Windows 上并发的模组库读取（短连接 busy_timeout 最长 5s）
            # 会锁住文件 → rmtree 中途抛 PermissionError。显式报「被占用」由用户
            # 稍后重试；可能留下半删目录（meta 已删时成为「残留目录」，由
            # create_profile 的残留指引兜底，⛔ 不静默接管）。
            raise ProfileBusyError(
                f"档案目录文件被占用，暂时无法删除：{canonical}"
                f"（{type(exc).__name__}）。请稍后重试"
            ) from exc
        current = load_config()
        if (current.active_profile or "").casefold() == canonical.casefold():
            updated = _validate_app_config(
                {**current.model_dump(), "active_profile": None}
            )
            save_config(updated)
            return updated
        return current


@contextmanager
def locked_active_profile() -> Iterator[str]:
    """在短程修改期间阻止切换或删除当前档案。"""
    with _LOCK:
        yield require_active_profile()


def require_active_profile() -> str:
    """返回当前激活档案的**规范名**（``active_profile`` 单一读取入口，架构文档 §4.6）。

    一切档案级读写（模组知识库 / NPC 库 / session 等）一律经本函数取档案名再传
    ``resolve_db_path`` / ``resolve_profile_path``，⛔ 禁业务模块自行
    ``load_config().active_profile``（多点读取必造成口径漂移）。

    - ``active_profile`` 为空 → :class:`ProfileRequiredError`（api 层映射 HTTP 409
      ``PROFILE_REQUIRED``）；⛔ **不静默建默认档案**（静默建档会让用户数据落进
      其不知情的目录，违背 PRD §1.6）；
    - 配置了激活档案但档案已不存在（目录被手工移除等）→ 同错（⛔ 不静默改指
      其他档案）；
    - 命中时返回 meta 里的**规范名**（与 :func:`set_active_profile` 同口径的
      大小写不敏感匹配），供调用方直接作路由键。

    Returns:
        激活档案的规范名。

    Raises:
        ProfileRequiredError: 没有可用的激活档案。
    """
    with _LOCK:
        active = load_config().active_profile
        if active is None or not active.strip():
            raise ProfileRequiredError(
                "没有激活的模组档案（请先创建或选择一个档案后再试）"
            )
        wanted = active.strip().casefold()
        match = next(
            (info for info in list_profiles() if info.name.casefold() == wanted), None
        )
        if match is None:
            raise ProfileRequiredError(
                f"激活的模组档案已不存在：{active.strip()}（请重新选择或创建档案）"
            )
        return match.name


def try_active_profile() -> str | None:
    """返回当前激活档案的**规范名**；无激活 / 已不存在时返回 ``None``（⛔ 不抛错）。

    与 :func:`require_active_profile` 的区别只在「无档案」这一分支：本函数用于
    **允许无档案**的场景（D4R1 拍板 #5：总控台查规在开团前未建档时也应能查全局规则，
    因此 ``console_chat`` 任务在创建时用本函数取一次**档案快照**，⛔ 不强制选档）。
    一切档案级**读写路由**仍必须走 :func:`require_active_profile`（单一口径）。

    Returns:
        激活档案规范名；无激活档案或档案已不存在时为 ``None``。
    """
    with _LOCK:
        active = load_config().active_profile
        if active is None or not active.strip():
            return None
        wanted = active.strip().casefold()
        match = next(
            (info for info in list_profiles() if info.name.casefold() == wanted), None
        )
        return None if match is None else match.name
