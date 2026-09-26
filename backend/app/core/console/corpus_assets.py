"""全局语料资产元数据（manifest 主源）与随包库路径解析（PRD F-01-1 / 排期 D4R1 拍板 #8）。

- **主源 = manifest.json**：``<resources_root>/corpus-gpl/manifest.json``（构建期管线
  D3-R2 产出；库内 ``corpus_meta`` 表是副本，三方对账见 ``scripts/retrieval_check.py``）；
- 出参字段映射（camelCase → manifest snake_case）：前五项**必有**（缺任一项 = 资产损坏
  → :class:`CorpusAssetError`），后四项 manifest 缺失时可为 ``None``；
- ⛔ 只读文件、只算路径，不做任何写操作；⛔ 不 import fastapi（core 层）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from app.core import config as config_core
from app.db import DB_KIND_GLOBAL_CORPUS, resolve_db_target

#: 语料 manifest 文件名（随包资产，构建期唯一写入口）
MANIFEST_FILENAME: Final[str] = "manifest.json"

#: 必有字段：（camelCase, manifest key, 类型）
REQUIRED_STR_FIELDS: Final[tuple[tuple[str, str], ...]] = (
    ("corpusVersion", "corpus_version"),
    ("builtAt", "built_at"),
    ("sourceStatement", "source_statement"),
)
REQUIRED_INT_FIELDS: Final[tuple[tuple[str, str], ...]] = (
    ("docCount", "doc_count"),
    ("chunkCount", "chunk_count"),
)

#: 可选计数字段（manifest 缺失 → 出参 null，⛔ 不编造 0）
OPTIONAL_INT_FIELDS: Final[tuple[tuple[str, str], ...]] = (
    ("navPageCount", "nav_page_count"),
    ("aliasCount", "alias_count"),
    ("spellMetaCount", "spell_meta_count"),
    ("navEdgesCount", "nav_edges_count"),
)


class CorpusAssetError(Exception):
    """全局语料资产缺失 / 不可读 / 结构损坏（api 层映射 500 ``CORPUS_NOT_FOUND``）。"""


@dataclass(frozen=True, slots=True)
class CorpusAssetInfo:
    """``GET /api/retrieval/corpus-meta`` 的数据源（字段与 HTTP 契约同形，camelCase）。"""

    corpus_version: str
    doc_count: int
    chunk_count: int
    built_at: str
    source_statement: str
    nav_page_count: int | None = None
    alias_count: int | None = None
    spell_meta_count: int | None = None
    nav_edges_count: int | None = None

    def to_payload(self) -> dict[str, object]:
        """投影成 camelCase 载荷（api 响应模型 / 自检脚本共用同一形状）。"""
        payload: dict[str, object] = {
            "corpusVersion": self.corpus_version,
            "docCount": self.doc_count,
            "chunkCount": self.chunk_count,
            "builtAt": self.built_at,
            "sourceStatement": self.source_statement,
        }
        for camel, _key in OPTIONAL_INT_FIELDS:
            payload[camel] = getattr(self, _camel_to_snake(camel))
        return payload


def _camel_to_snake(name: str) -> str:
    """``navPageCount`` → ``nav_page_count``（仅本模块内部使用）。"""
    out: list[str] = []
    for char in name:
        if char.isupper():
            out.append("_")
            out.append(char.lower())
        else:
            out.append(char)
    return "".join(out)


def corpus_gpl_dir() -> Path:
    """随包语料目录（``<resources_root>/corpus-gpl``；可能不存在）。"""
    return config_core.resolve_resources_root() / config_core.CORPUS_GPL_DIRNAME


def manifest_path() -> Path:
    """语料 manifest 绝对路径。"""
    return corpus_gpl_dir() / MANIFEST_FILENAME


def global_corpus_db_path() -> Path:
    """全局语料库绝对路径（只读随包资产；构建期 staging 例外见 ``db/paths.py``）。"""
    return resolve_db_target(DB_KIND_GLOBAL_CORPUS).path


def _require_str(raw: dict[str, Any], key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise CorpusAssetError(f"语料 manifest 缺少必填字段：{key}")
    return value


def _require_int(raw: dict[str, Any], key: str) -> int:
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise CorpusAssetError(f"语料 manifest 的 {key} 必须是整数")
    return value


def _optional_int(raw: dict[str, Any], key: str) -> int | None:
    value = raw.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise CorpusAssetError(f"语料 manifest 的 {key} 必须是整数或缺失")
    return value


def read_corpus_assets() -> CorpusAssetInfo:
    """读取随包 manifest 并投影成 :class:`CorpusAssetInfo`。

    Raises:
        CorpusAssetError: 文件缺失 / 不可读 / 非 JSON 对象 / 必有字段缺失或类型错。
    """
    path = manifest_path()
    if not path.is_file():
        raise CorpusAssetError(f"全局知识库资产缺失：找不到 {MANIFEST_FILENAME}（{path}）")
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CorpusAssetError(f"全局知识库资产不可读：{path}") from exc
    try:
        parsed = json.loads(raw_text)
    except ValueError as exc:
        raise CorpusAssetError("全局知识库 manifest 解析失败（非合法 JSON）") from exc
    if not isinstance(parsed, dict):
        raise CorpusAssetError("全局知识库 manifest 结构非法（顶层不是对象）")

    values: dict[str, object] = {}
    for camel, key in REQUIRED_STR_FIELDS:
        values[camel] = _require_str(parsed, key)
    for camel, key in REQUIRED_INT_FIELDS:
        values[camel] = _require_int(parsed, key)
    for camel, key in OPTIONAL_INT_FIELDS:
        values[camel] = _optional_int(parsed, key)

    return CorpusAssetInfo(
        corpus_version=str(values["corpusVersion"]),
        doc_count=int(values["docCount"]),  # type: ignore[arg-type]
        chunk_count=int(values["chunkCount"]),  # type: ignore[arg-type]
        built_at=str(values["builtAt"]),
        source_statement=str(values["sourceStatement"]),
        nav_page_count=values["navPageCount"],  # type: ignore[arg-type]
        alias_count=values["aliasCount"],  # type: ignore[arg-type]
        spell_meta_count=values["spellMetaCount"],  # type: ignore[arg-type]
        nav_edges_count=values["navEdgesCount"],  # type: ignore[arg-type]
    )


__all__ = [
    "MANIFEST_FILENAME",
    "OPTIONAL_INT_FIELDS",
    "REQUIRED_INT_FIELDS",
    "REQUIRED_STR_FIELDS",
    "CorpusAssetError",
    "CorpusAssetInfo",
    "corpus_gpl_dir",
    "global_corpus_db_path",
    "manifest_path",
    "read_corpus_assets",
]