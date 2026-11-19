"""全局预设 NPC 库（core 层；PRD F-03-3 / §7.3 / §1.6「全局数据不进档案」）。

存储（D5R1 拍板 #1「纯文件方案」）::

    <data_dir>/presets/library.json                    索引 + 人物元数据（唯一真相源）
    <data_dir>/presets/portraits/<characterId>.<ext>   立绘文件（png / jpg / webp）

- ⛔ 不建 sqlite 库、⛔ 不碰 db 层五库注册表；
- ⛔ 不进 ``save/<档案>/``（PRD §1.6 L80：预设人格库与二创角色库属全局数据，不随档案切换）；
- 落盘一律经 :mod:`app.core.fsatomic`：索引走文本原子写、立绘走二进制原子写；
- 建库语义：首次从随包 seed 建库并复制立绘；已有库按 ``builtinRevision`` 一次性
  安装新增内容包。安装完成后不再补种，删除人物永久生效、重启不复活。

导入口径（D5R1 拍板 #3）：只认 ``spec == "chara_card_v2"`` 且 ``data.name`` 为非空字符串；
``data`` 常用字段原样保留进 ``card``，并叠加 curtain 元数据（id / group=custom /
importedAt / source=import）。解析失败 / spec 不符 / name 空 → :class:`PresetInvalidError`
（HTTP 层映射 422 ``PRESET_INVALID``）。

人物标识（characterId，D5R1 自定项）：seed 人物用固定可读别名（如 ``race-elf``），
导入人物用 ``uuid4().hex``（32 位十六进制）。两种都满足 :data:`CHARACTER_ID_PATTERN`
（字母数字与 ``-`` / ``_``，⛔ 不含点号与路径分隔符），因此立绘文件名
``<characterId>.<ext>`` 天然不可穿越目录。

⛔ 本模块不 import fastapi、不含 HTTP 概念（状态码与错误码映射在
``app/api/modules/presets.py``）。
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import threading
import uuid
from pathlib import Path
from typing import Final

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic.alias_generators import to_camel

from app.core import config as config_core
from app.core.fsatomic import atomic_write_bytes, atomic_write_text, utc_now_iso

# ---------------------------------------------------------------------------
# 常量口径
# ---------------------------------------------------------------------------

#: 预设库根目录名（``<data_dir>/presets``；PRD §1.6「全局数据不进档案」）
PRESETS_DIRNAME: Final[str] = "presets"

#: 库索引文件名（唯一真相源）
LIBRARY_FILENAME: Final[str] = "library.json"

#: 立绘目录名（``<data_dir>/presets/portraits``）
PORTRAITS_DIRNAME: Final[str] = "portraits"

#: 随包种子目录名（``backend/app/core/presets/seed/library.json``）
SEED_DIRNAME: Final[str] = "seed"

#: 库文档版本号（结构演进时递增；D5R1 = 1）
LIBRARY_VERSION: Final[int] = 1

#: 传奇 NPC v1 内容更新；与索引结构版本分开，防止重启补回已删除人物。
BUILTIN_REVISION: Final[int] = 1

#: 三个组 id（D5R1 拍板 #4；⛔ 集合与顺序都固定）
GROUP_COMMUNITY: Final[str] = "community"
GROUP_RACES: Final[str] = "races"
GROUP_CUSTOM: Final[str] = "custom"
GROUP_IDS: Final[tuple[str, str, str]] = (GROUP_COMMUNITY, GROUP_RACES, GROUP_CUSTOM)

#: 导入 JSON 内容上限（UTF-8 编码后；D5R1 拍板 #2）
MAX_JSON_BYTES: Final[int] = 1 * 1024 * 1024

#: 立绘上限（base64 解码后字节数；D5R1 拍板 #2）
MAX_PORTRAIT_BYTES: Final[int] = 5 * 1024 * 1024

#: base64 预检上限（解码后字节数换算成编码字符数的整数上界）
MAX_PORTRAIT_BASE64_CHARS: Final[int] = (MAX_PORTRAIT_BYTES // 3 + 2) * 4

#: mimeType 白名单 → 立绘文件扩展名（⛔ 不新增格式）
MIME_TO_EXT: Final[dict[str, str]] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
}

#: 立绘文件扩展名白名单（反查 / 清理用）
PORTRAIT_EXTS: Final[tuple[str, ...]] = ("png", "jpg", "webp")

#: characterId 格式（字母数字 + ``-`` / ``_``；⛔ 不含点号与路径分隔符）
CHARACTER_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")

#: 人物来源：随包占位 / 用户导入
SOURCE_SEED: Final[str] = "seed"
SOURCE_IMPORT: Final[str] = "import"

#: chara_card_v2 ``data`` 段原样保留的文本字段（D5R1 拍板 #3 清单）
CARD_TEXT_FIELDS: Final[tuple[str, ...]] = (
    "name",
    "description",
    "personality",
    "scenario",
    "first_mes",
    "mes_example",
    "creator_notes",
    "system_prompt",
    "post_history_instructions",
    "creator",
    "character_version",
)

#: chara_card_v2 ``data`` 段原样保留的字符串数组字段
CARD_LIST_FIELDS: Final[tuple[str, ...]] = ("alternate_greetings", "tags")

#: description 摘要长度（列表投影用；全文留在 ``card`` 里）
DESCRIPTION_SUMMARY_CHARS: Final[int] = 160

#: 统一模型口径：Python 侧 snake_case，落盘 / 对外 camelCase（架构文档 §2.2）
_MODEL_CONFIG = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


# ---------------------------------------------------------------------------
# 错误类型（⛔ 不含 HTTP 语义：状态码 / error_code 由 api 层映射）
# ---------------------------------------------------------------------------


class PresetError(Exception):
    """预设库错误基类。"""


class PresetInvalidError(PresetError):
    """用户输入非法：JSON 损坏 / spec 不符 / name 空 / 立绘超限 / 格式非白名单 / base64 非法。

    api 层映射 HTTP **422** ``PRESET_INVALID``（D5R1 拍板 #5 两新码之一）。
    """


class PresetNotFoundError(PresetError):
    """目标人物或立绘不存在（api 层映射 HTTP **404** ``PRESET_NOT_FOUND``）。"""


class PresetLibraryCorruptError(PresetError):
    """库索引（``library.json``）或随包 seed 缺失 / 损坏。

    ⛔ 不新增第三个错误码：api 层复用既有 ``CONFIG_INVALID``（500）表达「本地数据文件
    损坏」——与 ``session_store.SessionCorruptError`` / ``ConfigCorruptError`` 同范式。
    """


# ---------------------------------------------------------------------------
# 索引模型（落盘形态 = camelCase）
# ---------------------------------------------------------------------------


class PresetPortrait(BaseModel):
    """立绘元数据（索引里的指针；真实字节在 ``portraits/<characterId>.<ext>``）。"""

    model_config = _MODEL_CONFIG

    ext: str
    mime_type: str
    updated_at: str

    @field_validator("ext")
    @classmethod
    def _validate_ext(cls, value: str) -> str:
        if value not in PORTRAIT_EXTS:
            raise ValueError("立绘扩展名不在白名单内")
        return value


class PresetCharacter(BaseModel):
    """预设人物索引条目；``card`` 存 chara_card_v2 的常用字段全文。"""

    model_config = _MODEL_CONFIG

    id: str
    name: str
    group: str
    builtin: bool = False
    description: str = ""
    note: str | None = None
    source: str
    imported_at: str | None = None
    portrait: PresetPortrait | None = None
    card: dict[str, object] = Field(default_factory=dict)

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        if not CHARACTER_ID_PATTERN.fullmatch(value):
            raise ValueError("人物 id 格式非法（仅字母数字与 - / _）")
        return value

    @field_validator("group")
    @classmethod
    def _validate_group(cls, value: str) -> str:
        if value not in GROUP_IDS:
            raise ValueError("人物所属组不在三组之内")
        return value

    @field_validator("name")
    @classmethod
    def _validate_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("人物名字不能为空")
        return cleaned

    def to_public_payload(self) -> dict[str, object]:
        """API 投影（⛔ 不含立绘字节，只给 ``hasPortrait`` 布尔）。"""
        return {
            "id": self.id,
            "name": self.name,
            "group": self.group,
            "builtin": self.builtin,
            "hasPortrait": self.portrait is not None,
            "description": summarize_description(self.description),
            "note": self.note,
            "source": self.source,
            "importedAt": self.imported_at,
        }


class PresetGroup(BaseModel):
    """一个分组（社区二创 / 经典种族 / 自定义）及其人物列表。"""

    model_config = _MODEL_CONFIG

    id: str
    title: str
    disclaimer: str | None = None
    characters: list[PresetCharacter] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        if value not in GROUP_IDS:
            raise ValueError("分组 id 不在三组之内")
        return value

    @field_validator("title")
    @classmethod
    def _validate_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("分组标题不能为空")
        return cleaned

    def find_character(self, character_id: str) -> PresetCharacter | None:
        return next((item for item in self.characters if item.id == character_id), None)


class PresetLibrary(BaseModel):
    """预设库索引文档（``<data_dir>/presets/library.json`` 的唯一真相源）。"""

    model_config = _MODEL_CONFIG

    version: int = LIBRARY_VERSION
    initialized_at: str | None = None
    builtin_revision: int = Field(default=0, ge=0)
    groups: list[PresetGroup]

    @model_validator(mode="after")
    def _validate_groups(self) -> PresetLibrary:
        ids = [group.id for group in self.groups]
        if len(ids) != len(set(ids)) or set(ids) != set(GROUP_IDS):
            raise ValueError("预设库必须恰好包含 community / races / custom 三组各一次")
        for group in self.groups:
            for character in group.characters:
                if character.group != group.id:
                    raise ValueError("人物所属组与所在分组不一致")
        return self

    def group(self, group_id: str) -> PresetGroup:
        for item in self.groups:
            if item.id == group_id:
                return item
        raise PresetLibraryCorruptError(f"预设库缺少分组：{group_id}")

    def find_character(self, character_id: str) -> PresetCharacter | None:
        for group in self.groups:
            found = group.find_character(character_id)
            if found is not None:
                return found
        return None

    def to_public_payload(self) -> dict[str, object]:
        """``GET /api/presets/library`` 的投影（三组 + 人物列表 + 计数）。"""
        return {
            "version": self.version,
            "initializedAt": self.initialized_at,
            "groups": [
                {
                    "id": group.id,
                    "title": group.title,
                    "disclaimer": group.disclaimer,
                    "count": len(group.characters),
                    "characters": [item.to_public_payload() for item in group.characters],
                }
                for group in self.groups
            ],
        }


# ---------------------------------------------------------------------------
# 路径解析（⛔ 一律经 config.get_data_dir()，不自拼绝对路径）
# ---------------------------------------------------------------------------

#: 进程内读写锁（读-改-写串行化；``RLock`` 允许 ``load_library`` 内嵌调用）
_LOCK: Final[threading.RLock] = threading.RLock()


def get_presets_dir() -> Path:
    """``<data_dir>/presets``（只算路径；目录由原子写按需创建）。"""
    return config_core.get_data_dir() / PRESETS_DIRNAME


def get_library_path() -> Path:
    """``<data_dir>/presets/library.json``。"""
    return get_presets_dir() / LIBRARY_FILENAME


def get_portraits_dir() -> Path:
    """``<data_dir>/presets/portraits``。"""
    return get_presets_dir() / PORTRAITS_DIRNAME


def get_seed_path() -> Path:
    """随包种子文件（``backend/app/core/presets/seed/library.json``）。"""
    return Path(__file__).resolve().parent / SEED_DIRNAME / LIBRARY_FILENAME


def get_portrait_path(character_id: str, ext: str) -> Path:
    """立绘文件路径；id 或扩展名非法 → :class:`PresetNotFoundError`（api 层 404）。"""
    if ext not in PORTRAIT_EXTS or not CHARACTER_ID_PATTERN.fullmatch(character_id):
        raise PresetNotFoundError(f"立绘路径非法：{character_id}")
    return get_portraits_dir() / f"{character_id}.{ext}"


# ---------------------------------------------------------------------------
# 索引读写
# ---------------------------------------------------------------------------


def _parse_library_document(text: str, origin: str) -> PresetLibrary:
    """按索引模型校验一份库文档；失败 → :class:`PresetLibraryCorruptError`。"""
    try:
        raw = json.loads(text)
    except ValueError as exc:
        raise PresetLibraryCorruptError(
            f"{origin} 不是合法 JSON（{type(exc).__name__}）"
        ) from exc
    try:
        return PresetLibrary.model_validate(raw)
    except ValidationError as exc:
        raise PresetLibraryCorruptError(
            f"{origin} 结构不合法（{exc.error_count()} 处失败）"
        ) from None


def _read_seed_library() -> PresetLibrary:
    """读取随包种子（打包资产缺失 = 本地安装损坏，非用户输入问题）。"""
    try:
        text = get_seed_path().read_text(encoding="utf-8")
    except OSError as exc:
        raise PresetLibraryCorruptError(
            "随包预置数据缺失，无法建立预设库（seed/library.json）"
        ) from exc
    return _parse_library_document(text, "随包预置数据")


def get_official_portrait_path(character: PresetCharacter) -> tuple[Path, str] | None:
    """官网肖像是随包立绘的可选版本。上传的预设肖像继续沿用。"""
    if not character.builtin or character.portrait is None:
        return None
    directory = get_seed_path().parent / "official-portraits"
    for mime_type, ext in MIME_TO_EXT.items():
        path = directory / f"{character.id}.{ext}"
        if path.is_file():
            stock = _read_seed_library().find_character(character.id)
            if stock is not None and stock.portrait == character.portrait:
                return path, mime_type
            return None
    return None


def resolve_portrait_path(
    character: PresetCharacter, style: config_core.NpcPortraitStyle | None = None,
) -> tuple[Path, str] | None:
    """按所选风格读取内置变体，沿用上传的肖像和其他预设的立绘。"""
    portrait = character.portrait
    if portrait is None:
        return None
    if style == "official":
        official = get_official_portrait_path(character)
        if official is not None:
            return official
    path = get_portrait_path(character.id, portrait.ext)
    return (path, portrait.mime_type) if path.is_file() else None


def _write_library(library: PresetLibrary) -> None:
    """整份原子落盘（camelCase；任何时刻磁盘上要么旧内容、要么完整新内容）。"""
    payload = (
        json.dumps(library.model_dump(mode="json", by_alias=True), ensure_ascii=False, indent=2)
        + "\n"
    )
    atomic_write_text(get_library_path(), payload)


def _copy_seed_portraits(characters: list[PresetCharacter]) -> None:
    """先复制图片再提交索引；失败时不记录已安装，下次加载可重试。"""
    for character in characters:
        if character.portrait is None:
            continue
        portrait = character.portrait
        source = get_seed_path().parent / PORTRAITS_DIRNAME / f"{character.id}.{portrait.ext}"
        try:
            payload = source.read_bytes()
        except OSError as exc:
            raise PresetLibraryCorruptError(
                f"随包预置立绘缺失：{character.id}"
            ) from exc
        atomic_write_bytes(get_portrait_path(character.id, portrait.ext), payload)


def _upgrade_builtin_content(library: PresetLibrary) -> PresetLibrary:
    """旧安装只加一次传奇卡包；保留自定义、用户改动和其它组的删除状态。"""
    if library.builtin_revision >= BUILTIN_REVISION:
        return library
    seeded = _read_seed_library()
    # 仅移除与旧种子完全相同的两个占位；改过卡片或上传过肖像的条目保留。
    legacy_path = get_seed_path().with_name("legacy-community-v0.json")
    try:
        legacy = [PresetCharacter.model_validate(item) for item in json.loads(
            legacy_path.read_text(encoding="utf-8")
        )]
    except (OSError, ValueError, TypeError) as exc:
        raise PresetLibraryCorruptError("旧版占位数据基线缺失或损坏") from exc
    community = library.group(GROUP_COMMUNITY)
    community.characters = [item for item in community.characters if item not in legacy]
    additions = [
        item.model_copy(deep=True)
        for item in seeded.group(GROUP_COMMUNITY).characters
        if library.find_character(item.id) is None
    ]
    _copy_seed_portraits(additions)
    community.characters.extend(additions)
    community.title = seeded.group(GROUP_COMMUNITY).title
    community.disclaimer = seeded.group(GROUP_COMMUNITY).disclaimer
    library.builtin_revision = BUILTIN_REVISION
    _write_library(library)
    return library


def load_library() -> PresetLibrary:
    """读取预设库；``library.json`` 不存在时用随包 seed 落盘建库（幂等）。

    旧库只安装一次传奇内容更新；安装后删除的人物不会被再次 load 复活。

    Raises:
        PresetLibraryCorruptError: 索引损坏，或随包 seed 缺失 / 损坏。
    """
    with _LOCK:
        path = get_library_path()
        if not path.is_file():
            seeded = _read_seed_library()
            library = PresetLibrary(
                version=seeded.version,
                initialized_at=utc_now_iso(),
                builtin_revision=BUILTIN_REVISION,
                groups=seeded.groups,
            )
            _copy_seed_portraits([
                item for group in library.groups for item in group.characters
            ])
            _write_library(library)
            return library
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise PresetLibraryCorruptError("预设库索引读取失败（library.json）") from exc
        return _upgrade_builtin_content(_parse_library_document(text, "预设库索引"))


# ---------------------------------------------------------------------------
# chara_card_v2 校验
# ---------------------------------------------------------------------------


def summarize_description(text: str) -> str:
    """description 摘要（列表投影用；超长截断，⛔ 不改 ``card`` 里的全文）。"""
    cleaned = " ".join(text.replace("【核心意象】", "").split())
    if len(cleaned) <= DESCRIPTION_SUMMARY_CHARS:
        return cleaned
    return cleaned[:DESCRIPTION_SUMMARY_CHARS] + "\u2026"


def parse_chara_card_v2(content_json: str) -> dict[str, object]:
    """校验 chara_card_v2 内容并抽取常用字段；失败 → :class:`PresetInvalidError`。

    ⛔ 只读不写：任何失败都不得落盘（导入是「先全量校验、后一次原子写」）。
    """
    if not isinstance(content_json, str) or not content_json.strip():
        raise PresetInvalidError("JSON 内容为空")
    if len(content_json.encode("utf-8")) > MAX_JSON_BYTES:
        raise PresetInvalidError(
            f"JSON 内容超过 {MAX_JSON_BYTES // (1024 * 1024)} MB 上限"
        )
    try:
        raw = json.loads(content_json)
    except ValueError as exc:
        raise PresetInvalidError("JSON 解析失败（不是合法 JSON）") from exc
    if not isinstance(raw, dict):
        raise PresetInvalidError("JSON 顶层必须是对象")
    if raw.get("spec") != "chara_card_v2":
        raise PresetInvalidError('spec 字段必须为 "chara_card_v2"')
    data = raw.get("data")
    if not isinstance(data, dict):
        raise PresetInvalidError("data 段缺失或不是对象")
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        raise PresetInvalidError("data.name 必须是非空字符串")

    card: dict[str, object] = {"name": name.strip()}
    for field_name in CARD_TEXT_FIELDS:
        value = data.get(field_name)
        if field_name == "name" or not isinstance(value, str):
            continue
        card[field_name] = value
    for field_name in CARD_LIST_FIELDS:
        value = data.get(field_name)
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            card[field_name] = list(value)
    return card


# ---------------------------------------------------------------------------
# 立绘（内容式上传：base64 + mimeType，⛔ 零 multipart 依赖）
# ---------------------------------------------------------------------------


def decode_portrait(image_base64: str, mime_type: str) -> bytes:
    """校验并解码立绘；任何失败 → :class:`PresetInvalidError`（⛔ 不静默截断）。"""
    if not isinstance(mime_type, str) or mime_type not in MIME_TO_EXT:
        raise PresetInvalidError("立绘仅支持 png / jpeg / webp（mimeType 不在白名单内）")
    if not isinstance(image_base64, str) or not image_base64.strip():
        raise PresetInvalidError("立绘内容为空")
    if len(image_base64) > MAX_PORTRAIT_BASE64_CHARS:
        raise PresetInvalidError(
            f"立绘超过 {MAX_PORTRAIT_BYTES // (1024 * 1024)} MB 上限"
        )
    try:
        payload = base64.b64decode(image_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise PresetInvalidError("立绘 base64 内容非法") from exc
    if not payload:
        raise PresetInvalidError("立绘内容为空")
    if len(payload) > MAX_PORTRAIT_BYTES:
        raise PresetInvalidError(
            f"立绘解码后超过 {MAX_PORTRAIT_BYTES // (1024 * 1024)} MB 上限"
        )
    return payload


def _remove_portrait_files(character_id: str, keep_ext: str | None = None) -> None:
    """删除该人物已存在的立绘（换格式时清掉旧扩展名；不存在则静默）。

    ``keep_ext`` = 本次刚落盘的扩展名（⛔ 不删它：清旧文件必须发生在写新文件**之后**，
    这样写失败时旧立绘原样保留，不会出现「索引说有立绘、文件却没了」的错位）。
    """
    if not CHARACTER_ID_PATTERN.fullmatch(character_id):
        return
    portraits_dir = get_portraits_dir()
    if not portraits_dir.is_dir():
        return
    for path in portraits_dir.glob(f"{character_id}.*"):
        if not path.is_file() or path.suffix.lstrip(".") not in PORTRAIT_EXTS:
            continue
        if keep_ext is not None and path.suffix == f".{keep_ext}":
            continue
        path.unlink(missing_ok=True)


def set_portrait(character_id: str, image_base64: str, mime_type: str) -> PresetCharacter:
    """写入 / 替换某人物立绘（先校验解码、后原子落盘并更新索引）。

    Raises:
        PresetInvalidError: 立绘超限 / mimeType 非白名单 / base64 非法。
        PresetNotFoundError: 人物不存在。
    """
    payload = decode_portrait(image_base64, mime_type)
    ext = MIME_TO_EXT[mime_type]
    with _LOCK:
        library = load_library()
        character = library.find_character(character_id)
        if character is None:
            raise PresetNotFoundError(f"预设人物不存在：{character_id}")
        # 顺序：先原子落新立绘（失败则旧文件与索引都原样不动）→ 清换格式前的
        # 旧扩展名文件 → 更新索引（索引是唯一真相源：索引说 hasPortrait 时文件必在）
        atomic_write_bytes(get_portrait_path(character_id, ext), payload)
        _remove_portrait_files(character_id, keep_ext=ext)
        character.portrait = PresetPortrait(
            ext=ext, mime_type=mime_type, updated_at=utc_now_iso()
        )
        _write_library(library)
        return character


def read_portrait(character_id: str, style: config_core.NpcPortraitStyle | None = None) -> tuple[bytes, str]:
    """读取立绘；返回 ``(字节, mimeType)``。

    Raises:
        PresetNotFoundError: 人物不存在 / 该人物无立绘 / 索引指向的文件缺失。
    """
    with _LOCK:
        library = load_library()
        character = library.find_character(character_id)
        if character is None or character.portrait is None:
            raise PresetNotFoundError(f"预设人物立绘不存在：{character_id}")
        resolved = resolve_portrait_path(character, style)
        if resolved is None:
            raise PresetNotFoundError(f"预设人物立绘文件缺失：{character_id}")
        path, mime_type = resolved
        try:
            return path.read_bytes(), mime_type
        except OSError as exc:
            raise PresetNotFoundError(f"预设人物立绘文件缺失：{character_id}") from exc


# ---------------------------------------------------------------------------
# 导入 / 删除
# ---------------------------------------------------------------------------


def _new_character_id(library: PresetLibrary) -> str:
    """分配新人物 id（uuid4 hex；极端重复时重试）。"""
    for _ in range(64):
        candidate = uuid.uuid4().hex
        if library.find_character(candidate) is None:
            return candidate
    raise PresetError("无法分配新人物 id（重复次数过多）")


def import_character(content_json: str) -> PresetCharacter:
    """导入一个 chara_card_v2 人物到**自定义组**（D5R1 拍板 #3）。

    Raises:
        PresetInvalidError: JSON 损坏 / spec 不符 / name 空 / 超 1MB。
    """
    card = parse_chara_card_v2(content_json)
    name = str(card["name"])
    with _LOCK:
        library = load_library()
        character = PresetCharacter(
            id=_new_character_id(library),
            name=name,
            group=GROUP_CUSTOM,
            builtin=False,
            description=str(card.get("description") or ""),
            note=None,
            source=SOURCE_IMPORT,
            imported_at=utc_now_iso(),
            portrait=None,
            card=card,
        )
        library.group(GROUP_CUSTOM).characters.append(character)
        _write_library(library)
        return character


def delete_character(character_id: str) -> None:
    """逐人物删除（不限组，内置占位同样可删）+ 连带删除立绘文件。

    Raises:
        PresetNotFoundError: 人物不存在。
    """
    with _LOCK:
        library = load_library()
        for group in library.groups:
            for index, item in enumerate(group.characters):
                if item.id != character_id:
                    continue
                del group.characters[index]
                _remove_portrait_files(character_id)
                _write_library(library)
                return
        raise PresetNotFoundError(f"预设人物不存在：{character_id}")


__all__ = [
    "CARD_LIST_FIELDS",
    "CARD_TEXT_FIELDS",
    "CHARACTER_ID_PATTERN",
    "DESCRIPTION_SUMMARY_CHARS",
    "GROUP_COMMUNITY",
    "GROUP_CUSTOM",
    "GROUP_IDS",
    "GROUP_RACES",
    "LIBRARY_FILENAME",
    "LIBRARY_VERSION",
    "MAX_JSON_BYTES",
    "MAX_PORTRAIT_BASE64_CHARS",
    "MAX_PORTRAIT_BYTES",
    "MIME_TO_EXT",
    "PORTRAITS_DIRNAME",
    "PORTRAIT_EXTS",
    "PRESETS_DIRNAME",
    "PresetCharacter",
    "PresetError",
    "PresetGroup",
    "PresetInvalidError",
    "PresetLibrary",
    "PresetLibraryCorruptError",
    "PresetNotFoundError",
    "PresetPortrait",
    "SOURCE_IMPORT",
    "SOURCE_SEED",
    "decode_portrait",
    "delete_character",
    "get_library_path",
    "get_portrait_path",
    "get_portraits_dir",
    "get_presets_dir",
    "get_seed_path",
    "import_character",
    "load_library",
    "parse_chara_card_v2",
    "read_portrait",
    "set_portrait",
    "summarize_description",
]
