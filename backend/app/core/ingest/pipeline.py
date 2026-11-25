"""模组投喂批次编排（排期 D3-R3，F-02-4 ①线）：文件清单 → 解析 → 切块向量化入库。

数据流（全程红线）：

- 入库**唯一入口** = :func:`app.core.rag.register_documents`（``db_kind="module_kb"``，
  ``save/<档案>/module-kb.db``；doc_id 幂等跳过语义不变），⛔ 不另起嵌入实例；
- 连接只经 :func:`app.db.db_connect`；档案路径只经 :func:`app.core.config.resolve_profile_path`；
- 扩展名白名单 ``.txt / .docx / .pdf``：白名单外文件**拒绝并计数**（⛔ 不静默跳过）；
- 文件缺失 / 解码失败 / 解析失败 / 空壳（含 pdf 无文本层）一律**显式计数 + 清单留痕**；
- **原始文件归档**（D3-R3 口径）：解析入库成功后把源文件复制到
  ``save/<档案>/modules/<moduleName>/<rel_path>``——同名同摘要 = 幂等跳过；
  **同名不同摘要 = 拒绝并计数**（⛔ 不静默覆盖；模组替换 / 删除语义属 Day 5 交接项，
  替换前同 rel_path 的新版本文件整体拒绝，入库与归档都不做）。

确定性口径（同源重复投喂取值一致）：

- ``corpus_version = "<档案名>/<moduleName>+<批次内容摘要 12 位>.p<解析器版本>"``（摘要 = 全部候选
  文件 ``rel_path + 内容 sha1`` 排序后的 sha1；模组侧口径，对应 R2 的目录 slug+清单摘要）；
- 模组文档 ID 由档案内模组、相对路径、源内容摘要、解析器和嵌入版本决定。批次摘要单独保留用于报告；
- ``module_id = "mod-" + sha1(档案名 + "\\n" + moduleName)[:12]``（确定性，由
  moduleName 派生；档案维度唯一，申报口径）；
- ``rel_path``：目录展开的条目 = 相对该目录的 posix 相对路径；直接罗列的文件 = 文件名。

core 层公共服务：⛔ 不 import fastapi、无 HTTP 概念；⛔ 零 corpus import。
"""

from __future__ import annotations

import hashlib
import logging
import os
import sqlite3
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from collections.abc import Sequence
from typing import Any, Final

from app.core import config as config_core
from app.core.fsatomic import atomic_write_bytes
from app.core.ingest.parsers import (
    CATEGORY_DECODE_FAILED,
    CATEGORY_PARSE_FAILED,
    FORMAT_DOCX,
    FORMAT_PDF,
    FORMAT_TXT,
    IngestParseError,
    parse_file,
)
from app.core.rag import DocumentInput, register_documents
from app.core.rag import embedding
from app.core.rag.store import DOCS_TABLE, IngestResult, find_module_document, purge_documents
from app.db import DB_KIND_MODULE_KB, db_connect

logger = logging.getLogger(f"uvicorn.error.{__name__}")

#: v1 = 无盐历史格式 +<digest12>；v2 = PDF 标题合成起（D7R0.5 包B B1b）。
PARSER_VERSION: Final[int] = 3

#: 扩展名白名单（小写、含点；任务卡拍板三件套）
SUPPORTED_EXTENSIONS: Final[frozenset[str]] = frozenset({".txt", ".docx", ".pdf"})

#: 扩展名 → 格式标识
_FORMAT_BY_EXTENSION: Final[dict[str, str]] = {
    ".txt": FORMAT_TXT,
    ".docx": FORMAT_DOCX,
    ".pdf": FORMAT_PDF,
}

#: 归档根目录名（``save/<档案>/modules/<moduleName>/``）
MODULES_DIRNAME: Final[str] = "modules"

#: 单批文件数上限（防御性，params 校验同值）
MAX_BATCH_FILES: Final[int] = 500

# --- 结局类别（全部显式计数，⛔ 无静默跳过） ------------------------------

#: 成功入库（新 doc）
CAT_INGESTED: Final[str] = "ingested"
#: doc_id 幂等跳过（重复投喂）
CAT_SKIPPED: Final[str] = "skipped"
#: 文件不存在
CAT_MISSING: Final[str] = "missing"
#: 扩展名白名单外（拒绝并计数）
CAT_UNSUPPORTED: Final[str] = "unsupported_ext"
#: 批次内完全重复的输入路径（去重计数）
CAT_DUPLICATE: Final[str] = "duplicate_input"
#: 批次内 rel_path 冲突（不同绝对路径映射到同一 rel_path）
CAT_CONFLICT: Final[str] = "rel_path_conflict"
#: 归档区已存在同名但内容不同的文件（⛔ 不静默覆盖；替换语义留 Day 5）
CAT_SOURCE_CONFLICT: Final[str] = "source_conflict"
#: 解析成功但正文为空白（空壳；含 pdf 无文本层 / 扫描件）
CAT_EMPTY: Final[str] = "empty_shell"
#: 解码失败 / 解析失败（类别名与 parsers 口径一致）
CAT_DECODE_FAILED: Final[str] = CATEGORY_DECODE_FAILED
CAT_PARSE_FAILED: Final[str] = CATEGORY_PARSE_FAILED

#: 归档侧动作（申报口径）
ARCHIVE_COPIED: Final[str] = "copied"
ARCHIVE_SKIPPED: Final[str] = "skipped"
ARCHIVE_FAILED: Final[str] = "failed"

#: 档案内路径片段的非法字符（与 config 层档案名规则同源；module_name 作目录名时折叠）
_ILLEGAL_PART_CHARS: Final[frozenset[str]] = frozenset('<>:"/\\|?*')


@dataclass(frozen=True, slots=True)
class FilePlanItem:
    """一个待处理候选文件（rel_path 为 posix 相对批次路径）。"""

    abs_path: Path
    rel_path: str
    fmt: str
    content_sha1: str


@dataclass(frozen=True, slots=True)
class FileOutcome:
    """一个输入文件的终局（类别 + 细节；成功含 doc_id / chunk 数 / 归档动作）。"""

    rel_path: str
    category: str
    detail: str | None = None
    doc_id: str | None = None
    chunk_count: int = 0
    archive: str | None = None


@dataclass(slots=True)
class IngestPlan:
    """投喂批次计划（清单阶段产物；``settled`` = 已定局的非候选结局清单）。"""

    profile: str
    module_name: str
    module_id: str
    corpus_version: str
    candidates: list[FilePlanItem]
    settled: list[FileOutcome]
    started_at: float = field(default_factory=time.perf_counter)


@dataclass(frozen=True, slots=True)
class ModuleIngestReport:
    """投喂批次总结（全部计数显式；任务 done 事件与验收脚本的数据源）。"""

    profile: str
    module_name: str
    module_id: str
    corpus_version: str
    outcomes: tuple[FileOutcome, ...]
    wall_seconds: float

    def count(self, category: str) -> int:
        """某结局类别的文件数。"""
        return sum(1 for outcome in self.outcomes if outcome.category == category)

    @property
    def total(self) -> int:
        """输入文件总数（总账对齐断言：各类别之和 == 输入数）。"""
        return len(self.outcomes)

    @property
    def chunk_total(self) -> int:
        """本批新入库 chunk 总数（幂等跳过不计）。"""
        return sum(
            outcome.chunk_count
            for outcome in self.outcomes
            if outcome.category == CAT_INGESTED
        )

    def _failure_lists(self) -> dict[str, list[dict[str, str]]]:
        """失败 / 拒绝清单（camelCase 键，显式留痕）。"""
        key_by_category = {
            CAT_MISSING: "missing",
            CAT_UNSUPPORTED: "unsupportedExt",
            CAT_DECODE_FAILED: "decodeFailed",
            CAT_PARSE_FAILED: "parseFailed",
            CAT_EMPTY: "emptyShell",
            CAT_DUPLICATE: "duplicateInput",
            CAT_CONFLICT: "relPathConflict",
            CAT_SOURCE_CONFLICT: "sourceConflict",
        }
        lists: dict[str, list[dict[str, str]]] = {
            key: [] for key in key_by_category.values()
        }
        for outcome in self.outcomes:
            key = key_by_category.get(outcome.category)
            if key is not None:
                entry = {"file": outcome.rel_path}
                if outcome.detail:
                    entry["reason"] = outcome.detail
                lists[key].append(entry)
        return lists

    def to_event_payload(self) -> dict[str, Any]:
        """done 事件 result 载荷（camelCase；计数与清单全显式）。"""
        failures = self._failure_lists()
        return {
            "profile": self.profile,
            "moduleName": self.module_name,
            "moduleId": self.module_id,
            "corpusVersion": self.corpus_version,
            "total": self.total,
            "ingested": self.count(CAT_INGESTED),
            "skipped": self.count(CAT_SKIPPED),
            "chunkTotal": self.chunk_total,
            "failed": failures,
            "failedTotal": sum(len(items) for items in failures.values()),
            "wallSeconds": round(self.wall_seconds, 2),
        }


def _sanitize_dir_part(name: str) -> str:
    """module_name → 归档目录名片段（非法字符折叠为 ``-``；与 config 层档案名规则同源）。"""
    cleaned = "".join("-" if char in _ILLEGAL_PART_CHARS else char for char in name)
    cleaned = cleaned.strip().rstrip(".")
    return cleaned or "unnamed-module"


def doc_id_for(corpus_version: str, rel_path: str) -> str:
    """旧批次文档 ID。用于识别升级前已提交但尚未完成归档的任务。"""
    return hashlib.sha1(f"{corpus_version}\n{rel_path}".encode("utf-8")).hexdigest()


def module_id_for(profile: str, module_name: str) -> str:
    """module_id 口径（申报）：``mod-`` + sha1(档案名 + moduleName) 前 12 位，确定性。"""
    digest = hashlib.sha1(f"{profile}\n{module_name}".encode("utf-8")).hexdigest()
    return f"mod-{digest[:12]}"


def title_path_for(rel_path: str) -> str:
    """rel_path → 标题路径（目录段 + 文件名去扩展名，「 > 」连接，同 R2 口径）。"""
    parts = rel_path.split("/")
    stem = parts[-1].rsplit(".", 1)[0] if "." in parts[-1] else parts[-1]
    return " > ".join([*parts[:-1], stem])


def _expand_inputs(file_paths: list[str]) -> list[tuple[Path, str]]:
    """展开输入清单为 ``(绝对路径, rel_path)`` 序列（目录递归、排序确定）。"""
    expanded: list[tuple[Path, str]] = []
    for raw in file_paths:
        path = Path(raw)
        if path.is_dir():
            for dirpath, dirnames, filenames in os.walk(path):
                dirnames.sort()
                for filename in sorted(filenames):
                    abs_path = Path(dirpath) / filename
                    rel_path = abs_path.relative_to(path).as_posix()
                    expanded.append((abs_path, rel_path))
        else:
            expanded.append((path, path.name))
    return expanded


def _file_hash(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha1").hexdigest()


def _batch_version(profile: str, module_name: str, files: Sequence[FilePlanItem]) -> str:
    digest = hashlib.sha1()
    for item in files:
        digest.update(f"{item.rel_path}\t{item.content_sha1}\n".encode("utf-8"))
    return f"{profile}/{module_name}+{digest.hexdigest()[:12]}.p{PARSER_VERSION}"


def build_plan(
    file_paths: list[str], module_name: str | None, profile: str
) -> IngestPlan:
    """清单阶段：展开 / 分类 / 定版（确定性 corpus_version 与 module_id）。

    白名单外、缺失、重复输入、rel_path 冲突、归档区同名异内容（source_conflict）
    在此直接定局（显式计数）；剩余候选按 rel_path 排序后进入解析入库阶段。
    """
    settled: list[FileOutcome] = []
    seen_inputs: set[str] = set()
    seen_rel: dict[str, Path] = {}
    candidates: list[FilePlanItem] = []

    for abs_path, rel_path in _expand_inputs(file_paths):
        key = os.path.normcase(str(abs_path))
        if key in seen_inputs:
            settled.append(FileOutcome(rel_path=rel_path, category=CAT_DUPLICATE))
            continue
        seen_inputs.add(key)

        if not abs_path.is_file():
            settled.append(FileOutcome(rel_path=rel_path, category=CAT_MISSING))
            continue
        suffix = abs_path.suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            settled.append(FileOutcome(rel_path=rel_path, category=CAT_UNSUPPORTED))
            continue
        rel_key = rel_path.casefold()
        if rel_key in seen_rel:
            settled.append(
                FileOutcome(
                    rel_path=rel_path,
                    category=CAT_CONFLICT,
                    detail=f"批次内 rel_path 冲突（首个占用：{seen_rel[rel_key].name}）",
                )
            )
            continue
        seen_rel[rel_key] = abs_path
        try:
            content_sha1 = _file_hash(abs_path)
        except OSError as exc:
            settled.append(
                FileOutcome(
                    rel_path=rel_path,
                    category=CAT_PARSE_FAILED,
                    detail=f"文件读取失败（{type(exc).__name__}）",
                )
            )
            continue
        candidates.append(
            FilePlanItem(
                abs_path=abs_path,
                rel_path=rel_path,
                fmt=_FORMAT_BY_EXTENSION[suffix],
                content_sha1=content_sha1,
            )
        )

    candidates.sort(key=lambda item: item.rel_path.casefold())
    if module_name is None or not module_name.strip():
        if candidates:
            first = candidates[0].rel_path.rsplit("/", 1)[-1]
            resolved_name = first.rsplit(".", 1)[0] if "." in first else first
        else:
            resolved_name = "未命名模组"
    else:
        resolved_name = module_name.strip()

    # 归档区同名异内容防御（⛔ 不静默覆盖）：已在归档区存在且摘要不同的同 rel_path
    # 文件整批拒绝（入库也不做），替换 / 删除语义属 Day 5 交接项。
    archive_dir = config_core.resolve_profile_path(
        profile, MODULES_DIRNAME, _sanitize_dir_part(resolved_name)
    )
    remaining: list[FilePlanItem] = []
    for item in candidates:
        target = archive_dir.joinpath(*item.rel_path.split("/"))
        if target.is_file():
            try:
                existing_sha1 = _file_hash(target)
            except OSError:
                existing_sha1 = ""
            if existing_sha1 and existing_sha1 != item.content_sha1:
                settled.append(
                    FileOutcome(
                        rel_path=item.rel_path,
                        category=CAT_SOURCE_CONFLICT,
                        detail="归档区已存在同名但内容不同的文件（不静默覆盖；替换语义留 Day 5）",
                    )
                )
                continue
        remaining.append(item)

    return IngestPlan(
        profile=profile,
        module_name=resolved_name,
        module_id=module_id_for(profile, resolved_name),
        corpus_version=_batch_version(profile, resolved_name, remaining),
        candidates=remaining,
        settled=settled,
    )


def _doc_meta(
    item: FilePlanItem, plan: IngestPlan, text_len: int, parse_detail: dict[str, Any]
) -> dict[str, Any]:
    """doc 级元数据（kb-spec §四 + 模组侧追加 module_id / 源文件名 / 格式）。"""
    stem = item.rel_path.rsplit("/", 1)[-1]
    stem = stem.rsplit(".", 1)[0] if "." in stem else stem
    return {
        **parse_detail,
        "module_id": plan.module_id,
        "module_name": plan.module_name,
        "source_file": item.rel_path,
        "format": item.fmt,
        "title": stem,
        "text_len": text_len,
        "corpus_version": plan.corpus_version,
        "parse_key": f"{PARSER_VERSION}:{item.fmt}:{item.content_sha1}",
    }


def _archive_path(item: FilePlanItem, plan: IngestPlan) -> Path:
    return config_core.resolve_profile_path(
        plan.profile, MODULES_DIRNAME, _sanitize_dir_part(plan.module_name),
        *item.rel_path.split("/"),
    )


def _archive_source(item: FilePlanItem, plan: IngestPlan) -> str:
    """同摘要幂等；进程中断时只留下完整的归档目标。"""
    target = _archive_path(item, plan)
    try:
        if target.is_file():
            return ARCHIVE_SKIPPED if _file_hash(target) == item.content_sha1 else ARCHIVE_FAILED
        data = item.abs_path.read_bytes()
        if hashlib.sha1(data).hexdigest() != item.content_sha1:
            return ARCHIVE_FAILED
        atomic_write_bytes(target, data)
    except OSError as exc:
        logger.warning("原件归档失败 %s: %s", item.rel_path, type(exc).__name__)
        return ARCHIVE_FAILED
    return ARCHIVE_COPIED


def ingest_one(item: FilePlanItem, plan: IngestPlan) -> FileOutcome:
    """单文件处理：解析 → 空壳过滤 → register_documents 唯一入库口 → 源文件归档。

    解析失败（``IngestParseError``）显式计数、**零入库**；其余异常（嵌入模型 /
    数据库等环境级错误）上抛——由任务执行体兜底网转 error 终局，⛔ 不静默吞。
    """
    started = time.perf_counter()
    parse_seconds = 0.0
    target = _archive_path(item, plan)
    # 上次已归档且清理了 inbox 时，可从同摘要的归档原件接续。
    if not item.abs_path.is_file():
        if not target.is_file():
            return FileOutcome(rel_path=item.rel_path, category=CAT_MISSING, detail="源文件与归档原件均已缺失")
        item = replace(item, abs_path=target)
    try:
        if _file_hash(item.abs_path) != item.content_sha1 or (
            target.is_file() and target != item.abs_path and _file_hash(target) != item.content_sha1
        ):
            return FileOutcome(rel_path=item.rel_path, category=CAT_SOURCE_CONFLICT,
                               detail="文件与原投喂清单的摘要不同，请重新上传原件")
        parse_key = f"{PARSER_VERSION}:{item.fmt}:{item.content_sha1}"
        legacy_ids = ()
        if embedding.DOCUMENT_EMBEDDING_REVISION == embedding.LEGACY_DOCUMENT_EMBEDDING_REVISION:
            legacy_versions = (plan.corpus_version, _batch_version(plan.profile, plan.module_name, [item]))
            legacy_ids = tuple(doc_id_for(version, item.rel_path) for version in legacy_versions)
        identity = f"{plan.module_id}\0{item.rel_path}\0{parse_key}\0{embedding.DOCUMENT_EMBEDDING_REVISION}"
        doc_id = hashlib.sha1(identity.encode("utf-8")).hexdigest()
        existing = find_module_document(plan.profile, doc_id, legacy_ids, parse_key)
        if isinstance(existing, IngestResult):
            doc_id = existing.doc_id
        elif existing is None:
            parse_started = time.perf_counter()
            parsed = parse_file(item.abs_path, item.fmt)
            parse_seconds = time.perf_counter() - parse_started
            text, detail = parsed.text, parsed.detail
        else:
            text, detail = existing.text, existing.meta
        if not isinstance(existing, IngestResult) and _file_hash(item.abs_path) != item.content_sha1:
            return FileOutcome(rel_path=item.rel_path, category=CAT_SOURCE_CONFLICT,
                               detail="源文件在解析期间发生变更，请重新上传原件")
    except IngestParseError as exc:
        return FileOutcome(rel_path=item.rel_path, category=exc.category, detail=exc.reason)
    except OSError:
        return FileOutcome(rel_path=item.rel_path, category=CAT_PARSE_FAILED, detail="无法读取源文件或归档原件")

    parsed_at = time.perf_counter()
    if isinstance(existing, IngestResult):
        result = existing
    else:
        if not text.strip():
            return FileOutcome(rel_path=item.rel_path, category=CAT_EMPTY,
                               detail="解析成功但正文为空白（空壳 / 无文本层，不入库）")
        result, = register_documents(
            [DocumentInput(
                doc_id=doc_id,
                text=text,
                title_path=title_path_for(item.rel_path),
                meta=_doc_meta(item, plan, len(text.strip()), detail),
            )],
            db_kind=DB_KIND_MODULE_KB, profile=plan.profile,
        )
    indexed_at = time.perf_counter()
    detail = None
    try:
        with db_connect(DB_KIND_MODULE_KB, profile=plan.profile) as conn:
            stale_ids = [str(row[0]) for row in conn.execute(
                f"SELECT doc_id FROM {DOCS_TABLE} "
                "WHERE json_extract(meta, '$.module_id') = ? "
                "AND json_extract(meta, '$.source_file') = ? AND doc_id <> ?",
                (plan.module_id, item.rel_path, doc_id),
            ).fetchall()]
        if stale_ids:
            purge_documents(stale_ids, db_kind=DB_KIND_MODULE_KB, profile=plan.profile)
    except sqlite3.Error as exc:
        logger.warning("旧版本清理失败 %s: %s", item.rel_path, exc)
        detail = "stale_purge_failed"
    archive = _archive_source(item, plan)
    if archive in {ARCHIVE_COPIED, ARCHIVE_SKIPPED}:
        inbox_dir = config_core.resolve_profile_path(plan.profile, "inbox")
        try:
            if item.abs_path.resolve().is_relative_to(inbox_dir.resolve()):
                item.abs_path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("无法清理已归档的 inbox 副本 %s: %s", item.abs_path, exc)
    logger.info("投喂阶段：format=%s parse_ms=%.0f lookup_and_verify_ms=%.0f index_ms=%.0f archive_ms=%.0f reused_parse=%s skipped=%s",
                item.fmt, parse_seconds * 1000, (parsed_at - started - parse_seconds) * 1000, (indexed_at - parsed_at) * 1000,
                (time.perf_counter() - indexed_at) * 1000, existing is not None, result.skipped)
    if result.skipped:
        return FileOutcome(
            rel_path=item.rel_path,
            category=CAT_SKIPPED,
            detail=detail,
            doc_id=doc_id,
            chunk_count=result.chunk_count,
            archive=archive,
        )
    return FileOutcome(
        rel_path=item.rel_path,
        category=CAT_INGESTED,
        detail=detail,
        doc_id=doc_id,
        chunk_count=result.chunk_count,
        archive=archive,
    )


def finalize_report(plan: IngestPlan, outcomes: list[FileOutcome]) -> ModuleIngestReport:
    """汇总批次总结（plan 定局清单 + 逐文件结局；wall 从 plan 创建起计）。"""
    return ModuleIngestReport(
        profile=plan.profile,
        module_name=plan.module_name,
        module_id=plan.module_id,
        corpus_version=plan.corpus_version,
        outcomes=tuple([*plan.settled, *outcomes]),
        wall_seconds=time.perf_counter() - plan.started_at,
    )


__all__ = [
    "ARCHIVE_COPIED",
    "ARCHIVE_FAILED",
    "ARCHIVE_SKIPPED",
    "CAT_CONFLICT",
    "CAT_DECODE_FAILED",
    "CAT_DUPLICATE",
    "CAT_EMPTY",
    "CAT_INGESTED",
    "CAT_MISSING",
    "CAT_PARSE_FAILED",
    "CAT_SKIPPED",
    "CAT_SOURCE_CONFLICT",
    "CAT_UNSUPPORTED",
    "MAX_BATCH_FILES",
    "MODULES_DIRNAME",
    "PARSER_VERSION",
    "SUPPORTED_EXTENSIONS",
    "FileOutcome",
    "FilePlanItem",
    "IngestPlan",
    "ModuleIngestReport",
    "build_plan",
    "doc_id_for",
    "finalize_report",
    "ingest_one",
    "module_id_for",
    "title_path_for",
]
