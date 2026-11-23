"""管线编排（排期 D3-R2）：目录直读 → 转码 → 清洗 → 导航分流 → 切块向量化建索引。

数据流（全程红线）：

- 入口仅**目录直读**（F-02-3 已删除，⛔ 无 zip 上传 / 解压入口）；
- 切块 / 嵌入 / 入库只经 :func:`app.core.rag.register_documents`（doc_id 幂等）；
- 连接只经 :func:`app.db.db_connect`；产物库路径只经 ``CURTAIN_DATA_DIR`` staging
  （:func:`run_build` 把输出目录注入该环境变量，复用 config 层解析链，⛔ 不自拼路径）；
- ``doc_id = sha1(corpus_version + "\\n" + rel_path)``（D3-R1 交接口径；rel_path
  统一 posix 相对路径，跨平台确定性）；
- 断点续传 = ``ingest_jobs`` 状态表（D3-R1 交接项）：中断重跑跳过 ``done`` 文件，
  进度可查询（``--stats``），跑批收尾后全为 ``done`` 明确终态（取舍已申报：
  终态表作为构建审计留痕保留在产物库内）；
- 失败不静默：解码失败 / 解析失败 / 空壳页 = 显式计数 + 清单进统计与 manifest。

产出六件套（``--out`` 目录）：``db/corpus-global.db``（索引）+ ``text/``（清洗后
UTF-8 文本树，Markdown）+ ``manifest.json``（版本号 + 条目数 + 统计）+
``LICENSE.gpl-3.0.txt`` + ``SOURCES.md``（来源声明）+ 库内 ``corpus_meta`` 表。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Final

from app.core import config as config_core
from app.core.rag import DocumentInput, register_documents
from app.db import (
    DB_KIND_GLOBAL_CORPUS,
    JOB_KIND_DECODE_FAILED,
    JOB_KIND_EMPTY,
    JOB_KIND_FAILED,
    JOB_KIND_HYBRID,
    JOB_KIND_NAV,
    JOB_KIND_VECTOR,
    JOB_STATUS_DONE,
    JOB_STATUS_FAILED,
    IngestJobEntry,
    db_connect,
    ensure_corpus_asset_tables,
    get_corpus_meta,
    insert_aliases,
    insert_nav_edges,
    insert_spell_meta,
    load_ingest_jobs,
    set_corpus_meta,
    upsert_ingest_job,
)

from corpus.cleaning import html_to_markdown
from corpus.decoding import decode_bytes
from corpus.navparse import (
    classify_page,
    parse_aliases,
    parse_nav_edges,
    parse_soup,
    parse_spell_tables,
)

#: 白名单扩展名（kb-spec §六.1：只收 .htm / .html）
TEXT_EXTENSIONS: Final[frozenset[str]] = frozenset({".htm", ".html"})

#: 每批提交给 register_documents 的文档数（减少连接开销）
REGISTER_BATCH_SIZE: Final[int] = 25

#: 进度日志粒度：每 200 文件或每 30 秒至少一行（排期口径）
PROGRESS_EVERY_FILES: Final[int] = 200
PROGRESS_EVERY_SECONDS: Final[float] = 30.0

#: 管线版本标记（写入 manifest / corpus_meta）
PIPELINE_ID: Final[str] = "d3r2"

#: 来源声明（PRD F-02-6 口径）
SOURCE_STATEMENT: Final[str] = (
    "规则知识库来源：开源项目《5E不全书》（DND5e_chm），许可证 GPL-3.0，"
    "上游仓库 https://github.com/DND5eChm/DND5e_chm；"
    "由《帷幕》构建期管线 corpus/ 完成转码、清洗、切块、向量化与建索引，运行时只读。"
)

#: GPL-3.0 全文兜底下载地址（沙盒网络已放行；优先用语料源自带 LICENSE）
GPL30_URL: Final[str] = "https://www.gnu.org/licenses/gpl-3.0.txt"

_SLUG_RE: Final[re.Pattern[str]] = re.compile(r"[^a-z0-9.\-]+")


class ResumeRequiredError(RuntimeError):
    """输出目录已有本任务的断点状态但未显式 ``--resume``（防误混跑）。"""


@dataclass(frozen=True, slots=True)
class FileEntry:
    """一个待处理语料文件（rel_path 为 posix 相对路径）。"""

    abs_path: Path
    rel_path: str
    size: int


@dataclass(slots=True)
class BuildStats:
    """跑批统计（全部计数显式，⛔ 无静默跳过）。"""

    corpus_version: str = ""
    files_total: int = 0
    candidates_total: int = 0
    processed: int = 0
    resumed_skip: int = 0
    vector_docs: int = 0
    nav_pages: int = 0
    hybrid_pages: int = 0
    skipped_nontext: int = 0
    empty_pages: list[str] = field(default_factory=list)
    decode_failures: list[str] = field(default_factory=list)
    failed_files: list[str] = field(default_factory=list)
    decode_gb18030: int = 0
    decode_utf8: int = 0
    chunk_total: int = 0
    alias_rows: int = 0
    spell_meta_rows: int = 0
    nav_edge_rows: int = 0
    nav_edges_broken: int = 0
    license_source: str = ""
    wall_seconds: float = 0.0
    stage_scan: float = 0.0
    stage_decode_clean: float = 0.0
    stage_nav_parse: float = 0.0
    stage_ingest: float = 0.0
    stage_finalize: float = 0.0


def scan_source(source: Path) -> tuple[list[FileEntry], list[str], frozenset[str]]:
    """扫描语料目录：返回（htm/html 候选清单（按 rel 排序）、非文本文件清单、
    全文件 casefold posix 相对路径集合（href 可达性判定用））。

    ``.git`` 目录跳过；排序保证跨平台确定性（--limit 分段可复现）。
    """
    candidates: list[FileEntry] = []
    nontext: list[str] = []
    known: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(source):
        dirnames[:] = sorted(d for d in dirnames if d != ".git")
        for filename in sorted(filenames):
            abs_path = Path(dirpath) / filename
            rel_path = abs_path.relative_to(source).as_posix()
            known.add(rel_path.casefold())
            if abs_path.suffix.lower() in TEXT_EXTENSIONS:
                candidates.append(
                    FileEntry(abs_path=abs_path, rel_path=rel_path, size=abs_path.stat().st_size)
                )
            else:
                nontext.append(rel_path)
    candidates.sort(key=lambda entry: entry.rel_path.casefold())
    return candidates, sorted(nontext), frozenset(known)


def source_digest(candidates: list[FileEntry]) -> str:
    """源清单摘要（rel_path + size 的 sha1 前 10 位）：corpus_version 确定性组件。"""
    hasher = hashlib.sha1()
    for entry in candidates:
        hasher.update(f"{entry.rel_path}\t{entry.size}\n".encode("utf-8"))
    return hasher.hexdigest()[:10]


def version_slug(source: Path) -> str:
    """语料根目录名 → 版本 slug（小写、非法字符折叠为 -）。"""
    return _SLUG_RE.sub("-", source.name.strip().lower().replace("_", "-")).strip("-")


def compute_corpus_version(
    source: Path,
    candidates: list[FileEntry],
    override: str | None = None,
) -> str:
    """corpus_version 口径（申报）：``<目录名 slug>+<源清单摘要>``，确定性——
    同源重复构建取值一致（与 --limit 无关，摘要看全量候选清单）。"""
    if override is not None and override.strip():
        return override.strip()
    return f"{version_slug(source)}+{source_digest(candidates)}"


def doc_id_for(corpus_version: str, rel_path: str) -> str:
    """doc_id = sha1(corpus_version + rel_path)（D3-R1 交接口径）。"""
    return hashlib.sha1(f"{corpus_version}\n{rel_path}".encode("utf-8")).hexdigest()


def title_path_for(rel_path: str) -> str:
    """rel_path → 标题路径「书 > 章节 > 词条」（目录段 + 文件名去扩展名）。"""
    parts = rel_path.split("/")
    stem = parts[-1].rsplit(".", 1)[0] if "." in parts[-1] else parts[-1]
    return " > ".join([*parts[:-1], stem])


def _doc_meta(entry: FileEntry, corpus_version: str, text_len: int, lang: str) -> dict:
    """doc 级元数据（kb-spec §四）。"""
    parts = entry.rel_path.split("/")
    stem = parts[-1].rsplit(".", 1)[0] if "." in parts[-1] else parts[-1]
    return {
        "title": stem,
        "source_book": parts[0] if len(parts) > 1 else "",
        "category": parts[1] if len(parts) > 2 else "",
        "rel_path": entry.rel_path,
        "text_len": text_len,
        "lang": lang,
        "corpus_version": corpus_version,
    }


def _stage_license(source: Path, out_dir: Path) -> str:
    """GPL-3.0 许可证文本落位（三级口径，⛔ 不自造文本）：

    1. 语料源目录自带 ``LICENSE*``（校验含 "GNU GENERAL PUBLIC LICENSE"）→ 复制；
    2. 否则从 gnu.org 下载；
    3. 皆失败 → 写占位说明文件，返回标记由总结申报补齐。
    """
    target = out_dir / "LICENSE.gpl-3.0.txt"
    for child in sorted(source.iterdir()):
        if child.is_file() and child.name.lower().startswith("licen"):
            raw = child.read_bytes()
            if "GNU GENERAL PUBLIC LICENSE" in decode_bytes(raw).text:
                target.write_bytes(raw)
                return "source-tree"
    try:
        with urllib.request.urlopen(GPL30_URL, timeout=20) as response:
            payload = response.read()
        if b"GNU GENERAL PUBLIC LICENSE" in payload:
            target.write_bytes(payload)
            return "gnu.org"
    except OSError:
        pass
    target.write_text(
        "GPL-3.0 许可证全文待补：构建时语料源目录无自带 LICENSE 且 gnu.org 下载失败，"
        "请监督方从 https://www.gnu.org/licenses/gpl-3.0.txt 补齐本文件。\n",
        encoding="utf-8",
        newline="\n",
    )
    return "placeholder"


def _write_sources_md(out_dir: Path, corpus_version: str, source_name: str) -> None:
    """来源声明（PRD F-02-6 消费素材）。"""
    (out_dir / "SOURCES.md").write_text(
        "# 来源声明\n\n"
        f"- {SOURCE_STATEMENT}\n"
        f"- 语料版本标识：``{corpus_version}``\n"
        f"- 语料快照：{source_name}（构建期目录直读，内容未经修改性再创作，"
        "仅做转码 / 清洗 / 结构化加工）\n"
        "- 随包文件：``LICENSE.gpl-3.0.txt`` 为 GPL-3.0 许可证全文（我方为 GPL 内容分发者）\n",
        encoding="utf-8",
        newline="\n",
    )


def _write_manifest(
    out_dir: Path,
    stats: BuildStats,
    *,
    doc_count: int,
    chunk_count: int,
) -> None:
    """manifest.json：版本号 + 条目数 + 全量统计（Day5 R1 只读信息页消费字段）。

    ``doc_count`` / ``chunk_count`` 取库内真相（断点续跑的跨进程累计口径）。
    """
    manifest = {
        "corpus_version": stats.corpus_version,
        "pipeline": PIPELINE_ID,
        "built_at": datetime.now(timezone.utc).isoformat(),
        "source_statement": SOURCE_STATEMENT,
        "files_total": stats.files_total,
        "candidates_total": stats.candidates_total,
        "doc_count": doc_count,
        "chunk_count": chunk_count,
        "nav_page_count": stats.nav_pages,
        "hybrid_page_count": stats.hybrid_pages,
        "skipped_nontext": stats.skipped_nontext,
        "skipped_empty": len(stats.empty_pages),
        "decode_fail_count": len(stats.decode_failures),
        "failed_count": len(stats.failed_files),
        "alias_count": stats.alias_rows,
        "spell_meta_count": stats.spell_meta_rows,
        "nav_edges_count": stats.nav_edge_rows,
        "nav_edges_broken": stats.nav_edges_broken,
        "license_source": stats.license_source,
        "wall_seconds": round(stats.wall_seconds, 2),
        "stage_seconds": {
            "scan": round(stats.stage_scan, 2),
            "decode_clean": round(stats.stage_decode_clean, 2),
            "nav_parse": round(stats.stage_nav_parse, 2),
            "ingest": round(stats.stage_ingest, 2),
            "finalize": round(stats.stage_finalize, 2),
        },
        "empty_pages": stats.empty_pages,
        "decode_failures": stats.decode_failures,
        "failed_files": stats.failed_files,
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _write_text_tree(out_dir: Path, rel_path: str, markdown: str) -> None:
    """清洗后 UTF-8 文本树：``text/<rel_path 去扩展名>.md``。"""
    stem = rel_path.rsplit(".", 1)[0] if "." in rel_path.rsplit("/", 1)[-1] else rel_path
    target = out_dir / "text" / f"{stem}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(markdown + "\n", encoding="utf-8", newline="\n")


def run_build(
    source: Path,
    out_dir: Path,
    *,
    limit: int | None = None,
    resume: bool = False,
    corpus_version: str | None = None,
    quiet: bool = False,
) -> BuildStats:
    """跑批主流程（自然退出；进度日志每 200 文件或 30 秒至少一行）。

    CURTAIN_DATA_DIR staging（拍板口径 #8）：本函数把 ``out_dir`` 注入
    ``CURTAIN_DATA_DIR``，产物库经 db 层路径解析落在 ``<out_dir>/db/corpus-global.db``，
    天然不碰运行时数据目录。

    Raises:
        ResumeRequiredError: 产物库已有本任务断点状态但未传 ``resume=True``。
        ValueError: 语料源目录不存在或不是目录。
    """
    source = source.resolve()
    if not source.is_dir():
        raise ValueError(f"语料源目录不存在或不是目录：{source}")
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    os.environ[config_core.DATA_DIR_ENV_VAR] = str(out_dir)

    stats = BuildStats()
    t_wall0 = time.perf_counter()

    t0 = time.perf_counter()
    candidates, nontext, known_files = scan_source(source)
    stats.stage_scan = time.perf_counter() - t0
    stats.candidates_total = len(candidates)
    stats.skipped_nontext = len(nontext)
    stats.files_total = len(candidates) + len(nontext)
    stats.corpus_version = compute_corpus_version(source, candidates, corpus_version)
    job_id = f"build:{stats.corpus_version}"
    todo = candidates[:limit] if limit is not None else candidates
    if not quiet:
        print(
            f"[扫描] 总文件 {stats.files_total}（htm/html {len(candidates)}，"
            f"非文本跳过 {len(nontext)}）；本次处理 {len(todo)}；"
            f"corpus_version={stats.corpus_version}",
            flush=True,
        )

    buffer: list[DocumentInput] = []
    pending_jobs: list[tuple[str, str]] = []  # (doc_id, kind) 与 buffer 一一对应
    rel_by_doc: dict[str, str] = {}

    def flush_buffer() -> None:
        """批量入库并按结果回写这批文档的断点状态（chunk 数精确）。"""
        if not buffer:
            return
        # register_documents 走独立短连接写库；本连接（资产表/断点表）不得
        # 持有未提交写事务，否则 WAL 单写者约束下互撞 database is locked。
        conn.commit()
        t_ingest0 = time.perf_counter()
        results = register_documents(buffer, db_kind=DB_KIND_GLOBAL_CORPUS)
        stats.stage_ingest += time.perf_counter() - t_ingest0
        counts = {result.doc_id: result.chunk_count for result in results}
        stats.chunk_total += sum(
            result.chunk_count for result in results if not result.skipped
        )
        for doc_id, kind in pending_jobs:
            job_entry = IngestJobEntry(
                job_id=job_id,
                doc_id=doc_id,
                rel_path=rel_by_doc[doc_id],
                kind=kind,
                status=JOB_STATUS_DONE,
                chunk_count=counts.get(doc_id, 0),
                detail=None,
            )
            upsert_ingest_job(conn, job_entry)
            jobs[doc_id] = job_entry
        buffer.clear()
        pending_jobs.clear()

    def mark_done(doc_id: str, rel_path: str, kind: str, detail: str | None = None) -> None:
        """导航 / 空壳 / 失败类文件即时落断点状态（不入向量库，无批缓冲）。"""
        entry = IngestJobEntry(
            job_id=job_id,
            doc_id=doc_id,
            rel_path=rel_path,
            kind=kind,
            status=JOB_STATUS_FAILED if kind == JOB_KIND_FAILED else JOB_STATUS_DONE,
            chunk_count=0,
            detail=detail,
        )
        upsert_ingest_job(conn, entry)
        jobs[doc_id] = entry

    last_progress = time.perf_counter()
    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        ensure_corpus_asset_tables(conn)
        conn.commit()
        jobs = load_ingest_jobs(conn, job_id)
        if jobs and not resume:
            raise ResumeRequiredError(
                f"产物库已有本任务断点状态（{len(jobs)} 条），"
                "续跑请加 --resume；重建请先清空输出目录"
            )

        for entry in todo:
            doc_id = doc_id_for(stats.corpus_version, entry.rel_path)
            existing = jobs.get(doc_id)
            if existing is not None and existing.status == JOB_STATUS_DONE:
                stats.resumed_skip += 1
                continue

            try:
                t_stage = time.perf_counter()
                decoded = decode_bytes(entry.abs_path.read_bytes())
                if decoded.failed:
                    # 解码失败 = 显式计数 + 清单 + 终态标记，⛔不切块/嵌入/入库
                    # （U+FFFD 垃圾不污染语料；replace 保底仅用于读出计数，红线 5）
                    stats.decode_failures.append(entry.rel_path)
                    mark_done(doc_id, entry.rel_path, JOB_KIND_DECODE_FAILED)
                    stats.processed += 1
                    continue
                if decoded.encoding == "gb18030":
                    stats.decode_gb18030 += 1
                else:
                    stats.decode_utf8 += 1

                soup = parse_soup(decoded.text)
                page = classify_page(soup)
                stats.stage_decode_clean += time.perf_counter() - t_stage

                if page.kind == "nav":
                    t_stage = time.perf_counter()
                    stats.alias_rows += insert_aliases(
                        conn, parse_aliases(soup, entry.rel_path, known_files)
                    )
                    edges = parse_nav_edges(soup, entry.rel_path, known_files)
                    stats.nav_edges_broken += sum(1 for e in edges if not e.reachable)
                    stats.nav_edge_rows += insert_nav_edges(conn, edges)
                    stats.spell_meta_rows += insert_spell_meta(
                        conn, parse_spell_tables(soup, entry.rel_path, known_files)
                    )
                    stats.stage_nav_parse += time.perf_counter() - t_stage
                    stats.nav_pages += 1
                    mark_done(doc_id, entry.rel_path, JOB_KIND_NAV)
                else:
                    t_stage = time.perf_counter()
                    cleaned = html_to_markdown(decoded.text)
                    stats.stage_decode_clean += time.perf_counter() - t_stage
                    if cleaned.text_len == 0:
                        stats.empty_pages.append(entry.rel_path)
                        mark_done(doc_id, entry.rel_path, JOB_KIND_EMPTY)
                    else:
                        kind = JOB_KIND_VECTOR
                        if page.kind == "hybrid":
                            kind = JOB_KIND_HYBRID
                            t_stage = time.perf_counter()
                            stats.alias_rows += insert_aliases(
                                conn, parse_aliases(soup, entry.rel_path, known_files)
                            )
                            edges = parse_nav_edges(soup, entry.rel_path, known_files)
                            stats.nav_edges_broken += sum(
                                1 for e in edges if not e.reachable
                            )
                            stats.nav_edge_rows += insert_nav_edges(conn, edges)
                            stats.spell_meta_rows += insert_spell_meta(
                                conn, parse_spell_tables(soup, entry.rel_path, known_files)
                            )
                            stats.stage_nav_parse += time.perf_counter() - t_stage
                            stats.hybrid_pages += 1
                        buffer.append(
                            DocumentInput(
                                doc_id=doc_id,
                                text=cleaned.markdown,
                                title_path=title_path_for(entry.rel_path),
                                meta=_doc_meta(
                                    entry, stats.corpus_version,
                                    cleaned.text_len, cleaned.lang,
                                ),
                            )
                        )
                        pending_jobs.append((doc_id, kind))
                        rel_by_doc[doc_id] = entry.rel_path
                        _write_text_tree(out_dir, entry.rel_path, cleaned.markdown)
                        stats.vector_docs += 1
                        if len(buffer) >= REGISTER_BATCH_SIZE:
                            flush_buffer()
            except Exception as exc:  # noqa: BLE001 - 失败显式计数 + 清单，不静默
                detail = f"{type(exc).__name__}: {exc}"
                stats.failed_files.append(f"{entry.rel_path}（{detail}）")
                # 当前文件若已入批缓冲则剔除（保持「失败文件零入库」语义）
                if buffer and buffer[-1].doc_id == doc_id:
                    buffer.pop()
                    pending_jobs.pop()
                mark_done(doc_id, entry.rel_path, JOB_KIND_FAILED, detail)

            stats.processed += 1
            now = time.perf_counter()
            if (
                stats.processed % PROGRESS_EVERY_FILES == 0
                or now - last_progress >= PROGRESS_EVERY_SECONDS
            ):
                last_progress = now
                conn.commit()
                if not quiet:
                    print(
                        f"[进度] {stats.processed}/{len(todo)}"
                        f"（向量 {stats.vector_docs} / 导航 {stats.nav_pages}"
                        f" / 混合 {stats.hybrid_pages} / 空壳 {len(stats.empty_pages)}"
                        f" / 断点跳过 {stats.resumed_skip} / 失败 {len(stats.failed_files)}）"
                        f" chunks={stats.chunk_total} 当前={entry.rel_path}",
                        flush=True,
                    )

        flush_buffer()

        t_final = time.perf_counter()
        stats.wall_seconds = time.perf_counter() - t_wall0
        stats.license_source = _stage_license(source, out_dir)
        _write_sources_md(out_dir, stats.corpus_version, source.name)
        # doc/chunk 总数以库内真相为准（断点续跑跨进程的累计口径；
        # 全程零向量文档时三表不存在，按 0 计）
        existing = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE name IN ('documents', 'chunks')"
            ).fetchall()
        }
        doc_total = (
            conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            if "documents" in existing
            else 0
        )
        chunk_total = (
            conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
            if "chunks" in existing
            else 0
        )
        _write_manifest(out_dir, stats, doc_count=doc_total, chunk_count=chunk_total)
        set_corpus_meta(
            conn,
            {
                "corpus_version": stats.corpus_version,
                "pipeline": PIPELINE_ID,
                "built_at": datetime.now(timezone.utc).isoformat(),
                "source_statement": SOURCE_STATEMENT,
                "doc_count": str(doc_total),
                "chunk_count": str(chunk_total),
                "nav_page_count": str(stats.nav_pages),
                "hybrid_page_count": str(stats.hybrid_pages),
                "alias_count": str(stats.alias_rows),
                "spell_meta_count": str(stats.spell_meta_rows),
                "nav_edges_count": str(stats.nav_edge_rows),
                "files_total": str(stats.files_total),
                "skipped_nontext": str(stats.skipped_nontext),
                "skipped_empty": str(len(stats.empty_pages)),
                "decode_fail_count": str(len(stats.decode_failures)),
                "failed_count": str(len(stats.failed_files)),
                "license_source": stats.license_source,
            },
        )
        stats.stage_finalize = time.perf_counter() - t_final
    return stats


def print_stats(out_dir: Path) -> int:
    """``--stats`` 模式：只读打印既有产物的 corpus_meta 与各表计数，自然退出。"""
    out_dir = out_dir.resolve()
    os.environ[config_core.DATA_DIR_ENV_VAR] = str(out_dir)
    db_file = out_dir / "db" / "corpus-global.db"
    if not db_file.is_file():
        print(f"[stats] 产物库不存在：{db_file}")
        return 1
    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        ensure_corpus_asset_tables(conn)
        meta = get_corpus_meta(conn)
        print("[corpus_meta]")
        for key in sorted(meta):
            print(f"  {key} = {meta[key]}")
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table')"
            ).fetchall()
        }
        for table in (
            "documents", "chunks", "alias_table", "spell_meta",
            "nav_edges", "ingest_jobs",
        ):
            if table in tables:
                count = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                print(f"[表] {table} = {count} 行")
        if "ingest_jobs" in tables:
            rows = conn.execute(
                "SELECT status, kind, COUNT(*) FROM ingest_jobs GROUP BY status, kind"
            ).fetchall()
            for status, kind, count in sorted(rows):
                print(f"[断点] status={status} kind={kind} → {count}")
    return 0


__all__ = [
    "PIPELINE_ID",
    "PROGRESS_EVERY_FILES",
    "PROGRESS_EVERY_SECONDS",
    "REGISTER_BATCH_SIZE",
    "SOURCE_STATEMENT",
    "TEXT_EXTENSIONS",
    "BuildStats",
    "FileEntry",
    "ResumeRequiredError",
    "compute_corpus_version",
    "doc_id_for",
    "print_stats",
    "run_build",
    "scan_source",
    "source_digest",
    "title_path_for",
    "version_slug",
]
