"""曲库构建期工具：四份只读 xlsx → 公共 RAG 管线 → 独立发布产物。

不被运行时代码导入，不收集进 exe。所有建库、切块、嵌入和 checkpoint
均走 app 公共面；默认强校验 237 张，测试可传入合成源的预期计数。
"""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
from typing import Iterator

_BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if _BACKEND_DIR.is_dir() and str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from openpyxl import load_workbook  # noqa: E402

from app.core import config as config_core  # noqa: E402
from app.core.rag.chunking import chunk_text  # noqa: E402
from app.core.rag.embedding import EMBEDDING_DIM, MODEL_NAME  # noqa: E402
from app.core.rag.store import DocumentInput, register_documents  # noqa: E402
from app.db import db_connect  # noqa: E402

SOURCE_FILES = {
    "帷幕曲库-战斗类卡片.xlsx": "战斗",
    "帷幕曲库-氛围类卡片.xlsx": "氛围",
    "帷幕曲库-环境音效卡片.xlsx": "环境音效",
    "帷幕曲库-情绪类卡片.xlsx": "情绪",
}
EXPECTED_COUNTS = dict(zip(SOURCE_FILES.values(), (56, 71, 30, 80), strict=True))
META_COLUMNS = (
    "seq", "tag_l2", "tag_sub", "title", "url", "author", "plays", "likes",
    "duration", "features", "query_scene",
)
SIDECARS = ("-wal", "-shm", "-journal")


class DataError(ValueError):
    """源数据或产物对账错误（CLI exit 1）。"""


def as_text(value: object) -> str:
    return "" if value is None else str(value)


def as_int(value: object) -> int | None:
    try:
        return int(str(value)) if isinstance(value, str) else (
            int(value) if value is not None and float(value).is_integer() else None
        )
    except (ValueError, TypeError, OverflowError):
        return None


def card_text(meta: dict) -> str:
    return "｜".join(f"{label}：{meta[key]}" for label, key in (
        ("类别", "category"), ("二级标签", "tag_l2"), ("副标签", "tag_sub"),
        ("曲目特点", "features"), ("提问场景", "query_scene"), ("曲目名", "title"),
    ))


def read_cards(source: Path, version: str = "audio-v1") -> tuple[list[DocumentInput], list[dict]]:
    """按位置消费固定四文件；整批校验先于任何入库或产物写入。"""
    documents: list[DocumentInput] = []
    sources: list[dict] = []
    seen: dict[str, str] = {}
    for filename, category in SOURCE_FILES.items():
        path = source / filename
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        workbook = load_workbook(path, read_only=True, data_only=True)
        count = 0
        try:
            sheet = workbook.active
            if sheet.max_column != 11:
                raise DataError(f"{filename}: 应为 11 列，实得 {sheet.max_column}")
            for row_number, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), 2):
                if all(value is None or value == "" for value in row):
                    continue
                seq = as_text(row[0])
                if not seq.strip():
                    raise DataError(f"{filename}:{row_number}: 序号为空但其余列非空")
                if seq in seen:
                    raise DataError(f"重复序号 {seq}: {seen[seq]} / {filename}")
                seen[seq] = filename
                meta = {key: as_int(value) if key in {"plays", "likes"} else as_text(value)
                        for key, value in zip(META_COLUMNS, row, strict=True)}
                meta = {"seq": meta.pop("seq"), "category": category, **meta}
                text = card_text(meta)
                if "\n" in text or "\r" in text:
                    raise DataError(f"{filename}:{row_number}: 打标字段包含换行，无法原样组成单行")
                title_path = f"曲库>{category}>{meta['tag_l2']}"
                chunks = chunk_text(text, title_path=title_path)
                if len(chunks) != 1 or chunks[0].content != text:
                    raise DataError(f"{filename}:{row_number}: 无法满足一卡一块原文契约")
                doc_id = hashlib.sha1(f"{version}\n{seq}".encode()).hexdigest()
                documents.append(DocumentInput(doc_id, text, title_path, meta))
                count += 1
        finally:
            workbook.close()
        if not count:
            raise DataError(f"{filename}: 空数据表")
        sources.append({"file": filename, "sha256": digest, "cards": count})
    return documents, sources


@contextmanager
def staging_data_dir(path: Path) -> Iterator[None]:
    """镜像 corpus 构建期注入；成功或异常均恢复原值（含原本未设置）。"""
    key = config_core.DATA_DIR_ENV_VAR
    previous = os.environ.get(key)
    os.environ[key] = str(path)
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = previous


def sidecars(db: Path) -> list[str]:
    return [db.name + suffix for suffix in SIDECARS if Path(str(db) + suffix).exists()]


def sources_markdown(documents: list[DocumentInput]) -> str:
    lines = ["# 预建曲库来源", "", "曲目链接来自 B 站公开歌单；本产物仅提供索引与跳转，"
             "不分发音频文件。曲目与音频版权归原作者所有。", ""]
    def cell(value: object) -> str:
        return str(value).replace("|", "&#124;").replace("\r\n", "<br>").replace("\n", "<br>").replace("\r", "<br>")
    for category in SOURCE_FILES.values():
        lines.extend([f"## {category}", "", "| 序号 | 曲目名 | 作者 | 链接 |", "|---|---|---|---|"])
        for doc in documents:
            if doc.meta["category"] == category:
                lines.append("| " + " | ".join(cell(doc.meta[key]) for key in ("seq", "title", "author", "url")) + " |")
        lines.append("")
    return "\n".join(lines)


def build_library(source: Path, out: Path, version: str = "audio-v1", *,
                  expected_counts: dict[str, int] | None = None) -> dict:
    started = time.perf_counter()
    source, out = source.resolve(), out.resolve()
    if source == out or source in out.parents or out in source.parents:
        raise DataError("源目录与产物目录必须互不包含，保护只读源数据")
    documents, sources = read_cards(source, version)
    counts = dict(Counter(doc.meta["category"] for doc in documents))
    expected = EXPECTED_COUNTS if expected_counts is None else expected_counts
    if counts != expected:
        raise DataError(f"卡数不符: expected={expected}, actual={counts}")
    target_db = out / "db/audio.db"
    if sidecars(target_db):
        raise DataError(f"旧产物存在 sidecar，拒绝覆盖: {sidecars(target_db)}")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".audio-stage-", dir=out.parent) as temporary:
        staging = Path(temporary)
        with staging_data_dir(staging):
            results = register_documents(documents, db_kind="audio")
            if len(results) != len(documents) or any(r.chunk_count != 1 or r.skipped for r in results):
                raise DataError("入库结果不满足一卡一文档一块")
            with db_connect("audio") as conn:
                actual = dict(conn.execute(
                    "SELECT json_extract(d.meta, '$.category'), COUNT(*) FROM chunks c "
                    "JOIN documents d ON d.doc_id=c.doc_id GROUP BY 1"
                ).fetchall())
                total = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
                if actual != counts or total != len(documents):
                    raise DataError("manifest-db 总账不符")
                checkpoint = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                if checkpoint[0] != 0:
                    raise RuntimeError(f"checkpoint 未完成: {tuple(checkpoint)}")
        db = staging / "db/audio.db"
        if sidecars(db):
            raise RuntimeError(f"关闭后残留 sidecar: {sidecars(db)}")
        manifest = {
            "version": version, "builtAt": datetime.now(timezone.utc).isoformat(),
            "cardTotal": len(documents), "byCategory": counts,
            "embeddingModel": MODEL_NAME, "embeddingDim": EMBEDDING_DIM,
            "dbBytes": db.stat().st_size, "sources": sources,
        }
        product = staging / "product"
        (product / "db").mkdir(parents=True)
        shutil.copy2(db, product / "db/audio.db")
        (product / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (product / "SOURCES.md").write_text(sources_markdown(documents), encoding="utf-8")
        (out / "db").mkdir(parents=True, exist_ok=True)
        for relative in ("db/audio.db", "manifest.json", "SOURCES.md"):
            os.replace(product / relative, out / relative)
    print(f"BUILD_OK cards={len(documents)} byCategory={json.dumps(counts, ensure_ascii=False)}")
    print(f"wall_s={time.perf_counter() - started:.2f} dbBytes={manifest['dbBytes']} sidecars={len(sidecars(target_db))}")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="四份 xlsx 所在目录（构建必填）")
    parser.add_argument("--out", type=Path, required=True, help="产物目录")
    parser.add_argument("--version", default="audio-v1")
    parser.add_argument("--stats", action="store_true", help="只读打印既有 manifest 即退")
    args = parser.parse_args(argv)
    if not args.stats and args.source is None:
        parser.error("构建必须提供 --source")
    try:
        if args.stats:
            print((args.out / "manifest.json").read_text(encoding="utf-8"))
        else:
            build_library(args.source, args.out, args.version)
    except (DataError, ValueError) as exc:
        print(f"DATA_ERROR: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"ENV_ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
