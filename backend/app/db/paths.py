"""数据库文件注册表与路径解析（架构文档 §三 / §4.3，排期 D2-R4）。

一库一文件口径：

============ =============== ==========================================
kind         文件            说明
============ =============== ==========================================
business     ``<data>/db/business.db``       任务终局快照等业务表
global_corpus``<resources>/corpus-gpl/db/corpus-global.db`` 全局不全书向量库（随包只读）
audio        ``<resources>/audio-library/db/audio.db`` 随包只读曲库
module_kb    ``save/<档案>/module-kb.db``     每档案一个模组知识库
npc_memory   ``save/<档案>/npc/<NPC>.db``     每 NPC 一个记忆点库
============ =============== ==========================================

档案库路径全部委托 :func:`app.core.config.resolve_profile_path`，复用其档案名校验与路径
穿越防护；本模块 ⛔ 不新设错误类型，⛔ 不自行拼接 ``save/`` 路径。

读写模式（D4R1 拍板 #31 方案 A「就地只读」）：

- **全局语料库** = 随包资产 ``<resources_root>/corpus-gpl/db/corpus-global.db``，
  ``readonly=True`` → 连接层以 ``immutable=1`` 只读 URI 打开；
  ⛔ 不建目录、⛔ 不进用户数据目录；
- **构建期 staging 例外**：``CURTAIN_DATA_DIR`` 显式注入（``corpus.cli --out``
  经 ``run_build`` 注入）时全局语料库解析到 ``<staging>/db/corpus-global.db`` 且可写
  ——保证不全书重建管线不被只读分支破坏（审计结论见 D4R1 总结）；
- 音频库复用上述三分支；显式 DATA_DIR 保留构建期 staging 可写语义。
- 其余三库恒可写（business / module_kb / npc_memory）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from app.core import config as config_core

#: 业务库（任务终局快照等后续业务表）
DB_KIND_BUSINESS: Final[str] = "business"

#: 全局不全书向量库
DB_KIND_GLOBAL_CORPUS: Final[str] = "global_corpus"

#: 曲库向量库（随包只读，显式 DATA_DIR 时为可写 staging）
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
}

#: 档案内数据库文件名
_PROFILE_DB_FILENAMES: Final[dict[str, str]] = {
    DB_KIND_MODULE_KB: "module-kb.db",
}

#: NPC 记忆库所在子目录
NPC_DB_DIRNAME: Final[str] = "npc"

#: 全局语料库文件名（随包资产；也是构建期 staging 落点文件名）
CORPUS_GLOBAL_DB_FILENAME: Final[str] = "corpus-global.db"

AUDIO_DB_FILENAME: Final[str] = "audio.db"
AUDIO_LIBRARY_DIRNAME: Final[str] = "audio-library"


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


@dataclass(frozen=True, slots=True)
class DbTarget:
    """一个库的解析结果：绝对路径 + 读写模式。

    ``readonly=True`` 用于随包全局语料库与曲库（方案 A 就地只读）：
    连接层据此以 ``file:...?immutable=1`` 打开，且零写路径。
    """

    path: Path
    readonly: bool


def _corpus_asset_path(resources_root: Path) -> Path:
    """随包语料库绝对路径：``<resources_root>/corpus-gpl/db/corpus-global.db``。"""
    return (
        resources_root
        / config_core.CORPUS_GPL_DIRNAME
        / DB_DIRNAME
        / CORPUS_GLOBAL_DB_FILENAME
    )


def _resolve_global_corpus_target() -> DbTarget:
    """解析全局语料库目标（随包只读 / 构建期 staging 可写两分支）。

    分支序与审计结论（D4R1）：

    1. ``CURTAIN_RESOURCES_DIR`` 显式注入（测试 / 生产态钩子）→ 只读随包资产：
       ``<resources>/corpus-gpl/db/corpus-global.db``；
    2. 否则若 ``CURTAIN_DATA_DIR`` 显式注入 = 构建期 staging（``corpus.cli --out`` 经
       :func:`corpus.pipeline.run_build` 注入该环境变量）→
       ``<staging>/db/corpus-global.db``，**可写**；不全书重建管线因此零改动可用
       （审计结论：构建期写通道不被只读分支破坏）；
    3. 否则 = dev 态探测仓库 ``resources/``（只读随包资产；生产态 = 安装目录，
       接线归 Day 9）。

    ⛔ 只读分支不建目录：随包资产缺失是**显式错误**（检索面 500 ``CORPUS_NOT_FOUND``），
    ⛔ 不是「静默建空库」。
    """
    explicit_resources = os.environ.get(config_core.RESOURCES_DIR_ENV_VAR)
    if explicit_resources is not None and explicit_resources.strip():
        # 显式资源根（测试 / 生产态钩子）优先于构建期 staging：仍是只读随包资产
        return DbTarget(
            _corpus_asset_path(config_core.resolve_resources_root()), True
        )
    staged = os.environ.get(config_core.DATA_DIR_ENV_VAR)
    if staged is not None and staged.strip():
        return DbTarget(
            Path(staged.strip()) / DB_DIRNAME / CORPUS_GLOBAL_DB_FILENAME,
            False,
        )
    return DbTarget(_corpus_asset_path(config_core.resolve_resources_root()), True)


def _resolve_audio_target() -> DbTarget:
    """RESOURCES 显式优先只读；DATA 显式 staging 可写；否则 dev 资产只读。"""
    explicit_resources = os.environ.get(config_core.RESOURCES_DIR_ENV_VAR)
    if explicit_resources is not None and explicit_resources.strip():
        return DbTarget(
            config_core.resolve_resources_root() / AUDIO_LIBRARY_DIRNAME
            / DB_DIRNAME / AUDIO_DB_FILENAME, True,
        )
    staged = os.environ.get(config_core.DATA_DIR_ENV_VAR)
    if staged is not None and staged.strip():
        return DbTarget(Path(staged.strip()) / DB_DIRNAME / AUDIO_DB_FILENAME, False)
    return DbTarget(
        config_core.resolve_resources_root() / AUDIO_LIBRARY_DIRNAME
        / DB_DIRNAME / AUDIO_DB_FILENAME, True,
    )


def resolve_db_target(
    kind: str,
    *,
    profile: str | None = None,
    name: str | None = None,
) -> DbTarget:
    """解析某类数据库的「路径 + 读写模式」（:func:`resolve_db_path` 的带模式版本）。

    路径规则与 :func:`resolve_db_path` 一致；语料库与音频库随包资产分支只读。

    Raises:
        ValueError: ``kind`` 非法，或全局库误传了档案参数。
        ProfileNameInvalidError: 档案名 / NPC 名非法，或出现路径穿越尝试。
    """
    if kind not in DB_KINDS:
        raise ValueError(f"未知数据库类型：{kind}（支持：{' / '.join(DB_KINDS)}）")

    if kind in (DB_KIND_GLOBAL_CORPUS, DB_KIND_AUDIO):
        _require_global_arguments(kind, profile, name)
        target = (_resolve_global_corpus_target() if kind == DB_KIND_GLOBAL_CORPUS
                  else _resolve_audio_target())
        if not target.readonly:
            target.path.parent.mkdir(parents=True, exist_ok=True)
        return target

    if kind in _GLOBAL_DB_FILENAMES:
        _require_global_arguments(kind, profile, name)
        db_dir = config_core.get_data_dir() / DB_DIRNAME
        db_dir.mkdir(parents=True, exist_ok=True)
        return DbTarget(db_dir / _GLOBAL_DB_FILENAMES[kind], False)

    if kind == DB_KIND_MODULE_KB:
        if profile is None or name is not None:
            raise ValueError("module_kb 库必须提供 profile 且不得提供 name")
        return DbTarget(
            config_core.resolve_profile_path(profile, _PROFILE_DB_FILENAMES[kind]),
            False,
        )

    if profile is None:
        raise ValueError("npc_memory 库必须提供 profile 与 name")
    npc_name = _resolve_npc_name(name)
    return DbTarget(
        config_core.resolve_profile_path(profile, NPC_DB_DIRNAME, f"{npc_name}.db"),
        False,
    )


def resolve_db_path(
    kind: str,
    *,
    profile: str | None = None,
    name: str | None = None,
) -> Path:
    """解析某类数据库文件的唯一合法路径（读写模式见 :func:`resolve_db_target`）。

    - 全局库：``profile`` / ``name`` 必须省略；只在可写分支按需建目录；
    - 模组知识库：必须给 ``profile``，不得给 ``name``；
    - NPC 记忆点库：``profile`` 与 ``name`` 都必须给，路径形如
      ``save/<档案>/npc/<NPC>.db``。

    档案路径**只计算、不建目录**：档案根目录由 ``core/config.create_profile`` 建立；
    本访问层按红线不代替配置层管理 ``save/`` 结构。

    Raises:
        ValueError: ``kind`` 非法，或全局库误传了档案参数。
        ProfileNameInvalidError: 档案名 / NPC 名非法，或出现路径穿越尝试。
    """
    return resolve_db_target(kind, profile=profile, name=name).path

__all__ = [
    "AUDIO_DB_FILENAME",
    "AUDIO_LIBRARY_DIRNAME",
    "CORPUS_GLOBAL_DB_FILENAME",
    "DB_DIRNAME",
    "DB_KIND_AUDIO",
    "DB_KIND_BUSINESS",
    "DB_KIND_GLOBAL_CORPUS",
    "DB_KIND_MODULE_KB",
    "DB_KIND_NPC_MEMORY",
    "DB_KINDS",
    "NPC_DB_DIRNAME",
    "DbTarget",
    "resolve_db_path",
    "resolve_db_target",
]
