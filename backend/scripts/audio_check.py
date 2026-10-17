"""D8R1 曲库验收四段断言链，无服务、无凭据、无 LLM。

唯一裸 sqlite3.connect 为 immutable URI 验收探针（只读既有产物，禁止建库）；
实际检索必须复制到临时 staging，走 retrieval.search 公共面，退出自动清理。
用法：python backend/scripts/audio_check.py --lib resources/audio-library [--source <xlsx目录>]
"""

from __future__ import annotations

import argparse
from contextlib import closing
import importlib.util
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
spec = importlib.util.spec_from_file_location("audio_builder", ROOT / "scripts/build_audio_library.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)

from app.core.rag.retrieval import search  # noqa: E402

DEFAULT_SOURCE = Path.home() / ".openclaw/workspace/Curtain/预建曲库"


def immutable_probe(db: Path) -> tuple[list[dict], int, dict, list[tuple]]:
    """验收探针例外：URI immutable=1，绝不创建或修改数据库。"""
    with closing(sqlite3.connect(db.resolve().as_uri() + "?immutable=1", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(row) for row in conn.execute("SELECT doc_id,title_path,content,meta FROM documents")]
        chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        categories = dict(conn.execute(
            "SELECT json_extract(d.meta, '$.category'), COUNT(*) FROM chunks c "
            "JOIN documents d ON d.doc_id=c.doc_id GROUP BY 1"
        ).fetchall())
        mismatches = conn.execute(
            "SELECT d.doc_id FROM documents d LEFT JOIN chunks c ON d.doc_id=c.doc_id "
            "GROUP BY d.doc_id HAVING COUNT(c.id)!=1 OR MIN(c.content)!=d.content"
        ).fetchall()
        conn.execute("SELECT COUNT(*) FROM documents").fetchone()
    return rows, chunks, categories, mismatches


def check_library(lib: Path, source: Path) -> int:
    failures: list[str] = []
    assertions = 0
    summary: dict = {}

    def check(ok: bool, label: str, detail: object = "") -> None:
        nonlocal assertions
        assertions += 1
        print(f"{'PASS' if ok else 'FAIL'} {label}: {detail}")
        if not ok:
            failures.append(label)

    try:
        db = lib / "db/audio.db"
        for relative in ("db/audio.db", "manifest.json", "SOURCES.md"):
            check((lib / relative).is_file(), "产物 " + relative)
        if not all((lib / relative).is_file() for relative in ("db/audio.db", "manifest.json", "SOURCES.md")):
            raise builder.DataError("产物缺失")
        before_hash = builder.hashlib.sha256(db.read_bytes()).hexdigest()
        before = builder.sidecars(db)
        rows, chunks, counts, mismatches = immutable_probe(db)
        metas = {row["doc_id"]: json.loads(row["meta"]) for row in rows}
        print("[1 总账]")
        check(len(rows) == 237, "documents=237", len(rows))
        check(chunks == 237, "chunks=237", chunks)
        check(counts == builder.EXPECTED_COUNTS, "JOIN byCategory", counts)
        check(not mismatches, "一卡一块且原文相同", len(mismatches))
        summary.update(documents=len(rows), chunks=chunks,
                       byCategory=json.dumps(counts, ensure_ascii=False, separators=(",", ":")))

        print("[2 manifest / db / 源 xlsx 三方对账]")
        manifest = json.loads((lib / "manifest.json").read_text(encoding="utf-8"))
        documents, sources = builder.read_cards(source, manifest["version"])
        source_counts = dict(builder.Counter(doc.meta["category"] for doc in documents))
        check(manifest["cardTotal"] == len(rows) == len(documents), "cardTotal 三方一致")
        check(manifest["byCategory"] == counts == source_counts, "byCategory 三方一致")
        check(manifest["sources"] == sources, "四源文件名/SHA256/cards 一致", len(sources))
        check(manifest["dbBytes"] == db.stat().st_size, "dbBytes", db.stat().st_size)
        check(manifest["embeddingModel"] == builder.MODEL_NAME and manifest["embeddingDim"] == 512,
              "模型/维度")
        check({d.doc_id: d.meta for d in documents} == metas, "全量十二键/URL 原文一致")
        check({d.doc_id: (d.text, d.title_path) for d in documents} ==
              {r["doc_id"]: (r["content"], r["title_path"]) for r in rows}, "全量文本/doc_id/title_path 一致")
        check((lib / "SOURCES.md").read_text(encoding="utf-8") == builder.sources_markdown(documents),
              "SOURCES 237 行与来源声明一致")

        print("[3 immutable 直读]")
        check(not before, "查询前零 sidecar", before)
        check(not builder.sidecars(db), "查询后零 sidecar", builder.sidecars(db))
        check(builder.hashlib.sha256(db.read_bytes()).hexdigest() == before_hash, "查询前后 DB 字节不变")
        summary.update(immutable="PASS" if not before and not builder.sidecars(db) else "FAIL",
                       source_cards=len(documents), dbBytes=db.stat().st_size, sidecars=len(builder.sidecars(db)))

        print("[4 公共面三查询 Top3 内容级包含]")
        cache = ROOT / ".cache"
        cache.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="audio-check-", dir=cache) as temporary:
            staging = Path(temporary)
            (staging / "db").mkdir()
            shutil.copy2(db, staging / "db/audio.db")
            with builder.staging_data_dir(staging):
                for query, target in (("Boss战", "Boss"), ("阴森地牢", "地牢"), ("克苏鲁", "克苏鲁")):
                    started = time.perf_counter()
                    hits = search(query, db_kind="audio", top_k=3)
                    wall = time.perf_counter() - started
                    matched = False
                    for hit in hits:
                        meta = metas[hit.doc_id]
                        matched |= ((meta["seq"] == "A02" or "Boss" in meta["tag_l2"]) if query == "Boss战"
                                    else target in meta["tag_l2"] or target in meta["features"])
                        print(f"  {query} seq={meta['seq']} title_path={hit.title_path} "
                              f"channels={','.join(sorted(hit.channels))} score={hit.score:.6f}")
                    check(matched, query + " Top3 内容命中", f"wall_s={wall:.3f}")
                    summary[query] = "PASS" if matched else "FAIL"
                    summary[query + "_wall_s"] = f"{wall:.3f}"
        check(not staging.exists(), "检索 staging 已清理")
        check(not builder.sidecars(db) and builder.hashlib.sha256(db.read_bytes()).hexdigest() == before_hash,
              "检索后原产物零写入/零 sidecar")
    except Exception as exc:
        failures.append(f"{type(exc).__name__}: {exc}")
        print("ERROR " + failures[-1])
    summary.update(assertions=assertions, failures=len(failures))
    print("SUMMARY")
    for key, value in summary.items():
        print(f"{key}={value}")
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lib", type=Path, required=True)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    args = parser.parse_args()
    return check_library(args.lib.resolve(), args.source.resolve())


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
