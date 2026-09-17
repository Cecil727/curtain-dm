"""数据库文件注册表与路径解析（架构文档 §三 / §4.3，排期 D2-R4）。

一库一文件口径：

============ =============== ==========================================
kind         文件            说明
============ =============== ==========================================
business     ``<data>/db/business.db``       任务终局快照等业务表
global_corpus``<data>/db/corpus-global.db``  全局不全书向量库
audio        ``<data>/db/audio.db``          曲库向量库
module_kb    ``save/<档案>/module-kb.db``     每档案一个模组知识库
npc_memory   ``save/<档案>/npc/<NPC>.db``     每 NPC 一个记忆点库
============ =============== ==========================================

档案库路径全部委托 :func:`app.core.config.resolve_profile_path`，复用其档案名校验与路径
穿越防护；本模块 ⛔ 不新设错误类型，⛔ 不自行拼接 ``save/`` 路径。
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from app.core import config as config_core

#: 业务库（任务终局快照等后续业务表）
DB_KIND_BUSINESS: Final[str] = "business"

#: 全局不全书向量库
DB_KIND_GLOBAL_CORPUS: Final[str] = "global_corpus"

#: 曲库向量库（本轮只登记路径；向量化在音频模块开发期）
DB_KIND_AUDIO: Final[str] = "audio"

#: 模组知识库（每个模组档案一个文件）
DB_KIND_MODULE_KB: Final[str] = "module_kb"

#: NPC 记忆点库（每个 NPC 一个文件）
DB_KIND_NPC_MEMORY: Final[str] = "npc_memory"

#: 全部合法库类型
DB_KINDS: Final[tuple[str, ...]] = (
    DB_KIND_BUSINESS,
    DB_KIND_GLOBAL_CORPUS,
    DB_KIND_AUDIO,
    DB_KIND_MODULE_KB,
    DB_KIND_NPC_MEMORY,
)

#: 数据目录内公共数据库子目录
DB_DIRNAME: Final[str] = "db"

#: 全局库文件名（kind → ``<data_dir>/db/<filename>``）
_GLOBAL_DB_FILENAMES: Final[dict[str, str]] = {
    DB_KIND_BUSINESS: "business.db",
    DB_KIND_GLOBAL_CORPUS: "corpus-global.db",
    DB_KIND_AUDIO: "audio.db",
}

#: 档案内数据库文件名
_PROFILE_DB_FILENAMES: Final[dict[str, str]] = {
    DB_KIND_MODULE_KB: "module-kb.db",
}

#: NPC 记忆库所在子目录
NPC_DB_DIRNAME: Final[str] = "npc"


def _require_global_arguments(
    kind: str, profile: str | None, name: str | None
) -> None:
    """校验全局库不接受档案名 / NPC 名参数。"""
    if profile is not None or name is not None:
        raise ValueError(f"{kind} 库是全局库，不接受 profile / name 参数")


def _resolve_npc_name(name: str | None) -> str:
    """校验并规范化 NPC 名（非法值复用 config 层既有异常）。"""
    if not isinstance(name, str):
        raise config_core.ProfileNameInvalidError("NPC 名必须是字符串")
    normalized = name.strip()
    if not normalized:
        raise config_core.ProfileNameInvalidError("NPC 名不能为空")
    if normalized in {".", ".."} or normalized.endswith("."):
        raise config_core.ProfileNameInvalidError("NPC 名不能是 . / .. 或以点号结尾")
    return normalized


def resolve_db_path(
    kind: str,
    *,
    profile: str | None = None,
    name: str | None = None,
) -> Path:
    """解析某类数据库文件的唯一合法路径。

    - 全局库：``profile`` / ``name`` 必须省略；调用时按需创建 ``<data_dir>/db/``；
    - 模组知识库：必须给 ``profile``，不得给 ``name``；
    - NPC 记忆点库：``profile`` 与 ``name`` 都必须给，路径形如
      ``save/<档案>/npc/<NPC>.db``。

    档案路径**只计算、不建目录**：档案根目录由 ``core/config.create_profile`` 建立；
    本访问层按红线不代替配置层管理 ``save/`` 结构。

    Raises:
        ValueError: ``kind`` 非法，或全局库误传了档案参数。
        ProfileNameInvalidError: 档案名 / NPC 名非法，或出现路径穿越尝试。
    """
    if kind not in DB_KINDS:
        raise ValueError(f"未知数据库类型：{kind}（支持：{' / '.join(DB_KINDS)}）")

    if kind in _GLOBAL_DB_FILENAMES:
        _require_global_arguments(kind, profile, name)
        db_dir = config_core.get_data_dir() / DB_DIRNAME
        db_dir.mkdir(parents=True, exist_ok=True)
        return db_dir / _GLOBAL_DB_FILENAMES[kind]

    if kind == DB_KIND_MODULE_KB:
        if profile is None or name is not None:
            raise ValueError("module_kb 库必须提供 profile 且不得提供 name")
        return config_core.resolve_profile_path(profile, _PROFILE_DB_FILENAMES[kind])

    if profile is None:
        raise ValueError("npc_memory 库必须提供 profile 与 name")
    npc_name = _resolve_npc_name(name)
    return config_core.resolve_profile_path(profile, NPC_DB_DIRNAME, f"{npc_name}.db")


__all__ = [
    "DB_DIRNAME",
    "DB_KIND_AUDIO",
    "DB_KIND_BUSINESS",
    "DB_KIND_GLOBAL_CORPUS",
    "DB_KIND_MODULE_KB",
    "DB_KIND_NPC_MEMORY",
    "DB_KINDS",
    "NPC_DB_DIRNAME",
    "resolve_db_path",
]
