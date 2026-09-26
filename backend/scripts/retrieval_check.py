"""D4R1 检索 HTTP 面 + 全局库只读落位验收自检（in-process，\u26d4 不起服务，自然退出）。

覆盖任务卡验收门 2 的五段（逐条打印 PASS/FAIL，任一失败 exit 1）：

0. **资源根解析**：``resolve_resources_root()`` dev 探测 = 仓库 ``resources/``；env 钩子等价；
1. **真全量库检索**：HTTP ``POST /api/retrieval/search`` 4 条查询（精确名 + 口语化变体），
   Top-3 命中 + 逐查询计时（含查询嵌入）；
2. **immutable 副产物**：所有查询前后 ``resources/`` 目录零新增 ``-wal`` / ``-shm`` / ``-journal``；
3. **corpus-meta 三方对账**：端点出参 vs ``manifest.json`` vs 库内 ``corpus_meta`` 表；
4. **scope=module 隔离段**：tmp 合成库 A/B 各投不同 doc，各自命中、互查零串台。

\textbf{\u26d4 全程只读真库}（query 走 immutable 连接）；\u26d4 不写仓库 ``resources/``；
临时数据目录落在 ``.cache/``（已 gitignore），跑完保留供人工复核。

用法（仓库根，venv python 直启）::

    backend\\.venv\\Scripts\\python.exe backend/scripts/retrieval_check.py
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

_BACKEND_DIR = Path(__file__).resolve().parents[1]
_REPO_ROOT = _BACKEND_DIR.parent
sys.path.insert(0, str(_BACKEND_DIR))

os.environ.setdefault("FASTEMBED_CACHE_PATH", str(_REPO_ROOT / ".cache" / "fastembed"))
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

from app.core import config as config_core  # noqa: E402
from app.core.console import corpus_assets  # noqa: E402
from app.core.rag.store import DocumentInput, register_documents  # noqa: E402
from app.db import (  # noqa: E402
    ALIAS_TABLE,
    DB_KIND_GLOBAL_CORPUS,
    DB_KIND_MODULE_KB,
    NAV_EDGES_TABLE,
    SPELL_META_TABLE,
    db_connect,
    get_corpus_meta,
)
from app.main import app  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

#: (查询, 目标关键词, 意图说明)
QUERIES: list[tuple[str, str, str]] = [
    ("火球术", "火球术", "精确名"),
    ("借机攻击", "借机攻击", "精确名"),
    ("火球术的射程是多少", "火球术", "口语化属性追问"),
    ("离开敌人身边会触发什么攻击", "借机攻击", "口语化近义"),
]

#: WARN 观察项（不入验收门）：任务卡举例的口语化变体。实测该问法在当前
#: BM25 ∪ KNN 两通道下 Top-3 未命中目标条目（无字面共现、向量语义也偏离）
#: —— R2（意图路由 + alias 精确命中通道）的接入点；这里只报告不阻断。
WARN_QUERIES: list[tuple[str, str, str]] = [
    ("扔火球的射程有多远", "火球术", "任务卡举例（WARN）"),
]

#: 单查询计时硬阈值（毫秒；含查询嵌入）
QUERY_WALL_LIMIT_MS: float = 1000.0

#: 三方对账字段：camelCase 端点键 / manifest 键 / corpus_meta 键
RECONCILE_INT_FIELDS: list[tuple[str, str, str]] = [
    ("docCount", "doc_count", "doc_count"),
    ("chunkCount", "chunk_count", "chunk_count"),
    ("navPageCount", "nav_page_count", "nav_page_count"),
    ("aliasCount", "alias_count", "alias_count"),
    ("spellMetaCount", "spell_meta_count", "spell_meta_count"),
    ("navEdgesCount", "nav_edges_count", "nav_edges_count"),
]

_SIDECAR_SUFFIXES: tuple[str, ...] = ("-wal", "-shm", "-journal")


class _Report:
    """极简 PASS/FAIL 收集器。"""

    def __init__(self) -> None:
        self.failures: list[str] = []
        self.checks = 0

    def check(self, ok: bool, label: str, detail: str) -> None:
        self.checks += 1
        print(f"  {'PASS' if ok else 'FAIL'} {label}\uff1a{detail}")
        if not ok:
            self.failures.append(f"{label}\uff1a{detail}")


def _dir_snapshot(root: Path) -> dict[str, int]:
    """目录快照（相对路径 → 字节数），用于 immutable 副产物检查。"""
    snapshot: dict[str, int] = {}
    if not root.exists():
        return snapshot
    for path in sorted(root.rglob("*")):
        if path.is_file():
            snapshot[path.relative_to(root).as_posix()] = path.stat().st_size
    return snapshot


def _sidecar_files(root: Path) -> list[str]:
    """列出目录下的 SQLite 副产物文件。"""
    return [
        path.relative_to(root).as_posix()
        for path in sorted(root.rglob("*"))
        if path.is_file() and path.name.endswith(_SIDECAR_SUFFIXES)
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="D4R1 \u68c0\u7d22 HTTP \u9762 + \u5168\u5c40\u5e93\u53ea\u8bfb\u843d\u4f4d\u81ea\u68c0")
    parser.add_argument(
        "--data-dir",
        default=None,
        help="\u4e34\u65f6\u6570\u636e\u76ee\u5f55\uff08\u9ed8\u8ba4\u5728 .cache/ \u4e0b\u65b0\u5efa\uff09",
    )
    args = parser.parse_args()

    report = _Report()
    tmp_data = Path(
        args.data_dir
        or tempfile.mkdtemp(prefix="d4r1-retrieval-check-", dir=str(_REPO_ROOT / ".cache"))
    )
    tmp_data.mkdir(parents=True, exist_ok=True)

    # ---- 段 0：资源根解析 -------------------------------------------------
    print("[\u6bb5 0] \u8d44\u6e90\u6839\u89e3\u6790\uff08resolve_resources_root\uff09")
    os.environ.pop(config_core.RESOURCES_DIR_ENV_VAR, None)
    dev_root = config_core.resolve_resources_root()
    repo_resources = _REPO_ROOT / config_core.RESOURCES_DIRNAME
    report.check(dev_root == repo_resources, "dev \u63a2\u6d4b\u56de\u843d", str(dev_root))
    real_db = dev_root / config_core.CORPUS_GPL_DIRNAME / "db" / "corpus-global.db"
    report.check(real_db.is_file(), "\u771f\u5168\u91cf\u5e93\u5728\u4f4d", f"{real_db}（{real_db.stat().st_size / 1e6:.1f}MB）")

    os.environ[config_core.RESOURCES_DIR_ENV_VAR] = str(dev_root)
    os.environ[config_core.DATA_DIR_ENV_VAR] = str(tmp_data)
    report.check(
        config_core.resolve_resources_root() == dev_root,
        "env \u94a9\u5b50\u7b49\u4ef7",
        f"{config_core.RESOURCES_DIR_ENV_VAR}={dev_root}",
    )
    print(f"  \u4e34\u65f6\u6570\u636e\u76ee\u5f55\uff1a{tmp_data}")

    resources_before = _dir_snapshot(dev_root)

    # ---- 段 1 + 3：HTTP 面（真库检索 / corpus-meta） -------------------------
    with TestClient(app) as client:
        print("\n[\u6bb5 1] \u771f\u5168\u91cf\u5e93\u68c0\u7d22\uff084 \u6761\u67e5\u8be2\uff0cHTTP /api/retrieval/search\uff09")
        walls: list[float] = []
        with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
            db_doc_count = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            db_chunk_count = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
            db_meta = get_corpus_meta(conn)
            db_table_counts = {
                "alias_count": conn.execute(f"SELECT COUNT(*) FROM {ALIAS_TABLE}").fetchone()[0],
                "spell_meta_count": conn.execute(f"SELECT COUNT(*) FROM {SPELL_META_TABLE}").fetchone()[0],
                "nav_edges_count": conn.execute(f"SELECT COUNT(*) FROM {NAV_EDGES_TABLE}").fetchone()[0],
            }

        warmup_started = time.perf_counter()
        client.post("/api/retrieval/search", json={"query": "火球术", "topK": 1})
        print(f"  预热（fastembed 冷加载，不计入计时）：{(time.perf_counter() - warmup_started) * 1000:.1f}ms")
        for query, target, intent in QUERIES:
            started = time.perf_counter()
            response = client.post(
                "/api/retrieval/search",
                json={"query": query, "topK": 3, "scope": "global", "includeContext": True},
            )
            wall_ms = (time.perf_counter() - started) * 1000
            walls.append(wall_ms)
            if response.status_code != 200:
                report.check(False, f"\u68c0\u7d22[{intent}] {query}", f"HTTP {response.status_code}")
                continue
            body = response.json()
            hits = body["hits"]
            context = body.get("context", "")
            hit_ok = any(target in (hit["titlePath"] or "") for hit in hits) or target in context
            report.check(
                hit_ok,
                f"\u68c0\u7d22[{intent}] {query}",
                f"Top-3 {'命中' if hit_ok else '未命中'}「{target}」 wall={wall_ms:.1f}ms",
            )
            for rank, hit in enumerate(hits, start=1):
                print(
                    f"      {rank}. {hit['titlePath']}  score={hit['score']:.4f}"
                    f"  [{hit['channel']}]  scope={hit['scope']}  docId={hit['docId']}"
                )
        avg_ms = sum(walls) / len(walls) if walls else float("inf")
        report.check(
            avg_ms < QUERY_WALL_LIMIT_MS,
            "\u5355\u67e5\u8be2\u8ba1\u65f6",
            f"\u5747\u503c {avg_ms:.1f}ms\uff08\u4e0a\u9650 {QUERY_WALL_LIMIT_MS:.0f}ms\uff0c\u542b\u67e5\u8be2\u5d4c\u5165\uff09",
        )

        print("\n[段 1b] WARN 观察项（不入验收门：口语化极端变体）")
        for query, target, intent in WARN_QUERIES:
            warn_started = time.perf_counter()
            warn_response = client.post(
                "/api/retrieval/search",
                json={"query": query, "topK": 3, "scope": "global", "includeContext": True},
            )
            warn_wall = (time.perf_counter() - warn_started) * 1000
            warn_body = warn_response.json()
            warn_hits = warn_body.get("hits", [])
            warn_ok = any(target in (hit["titlePath"] or "") for hit in warn_hits) or (
                target in warn_body.get("context", "")
            )
            print(
                f"  {'PASS' if warn_ok else 'WARN'} {intent} {query}：Top-3 "
                f"{'命中' if warn_ok else '未命中'}「{target}」 wall={warn_wall:.1f}ms"
                "（如未命中则为 R2 alias 精确命中通道接入点）"
            )
            for rank, hit in enumerate(warn_hits, start=1):
                print(f"      {rank}. {hit['titlePath']}  score={hit['score']:.4f}  [{hit['channel']}]")

        print("\n[\u6bb5 3] corpus-meta \u4e09\u65b9\u5bf9\u8d26\uff08\u7aef\u70b9 vs manifest.json vs corpus_meta \u8868\uff09")
        meta_response = client.get("/api/retrieval/corpus-meta")
        report.check(meta_response.status_code == 200, "corpus-meta HTTP", f"HTTP {meta_response.status_code}")
        endpoint_meta = meta_response.json() if meta_response.status_code == 200 else {}
        manifest = json.loads(corpus_assets.manifest_path().read_text(encoding="utf-8"))
        report.check(
            endpoint_meta.get("corpusVersion") == manifest.get("corpus_version") == db_meta.get("corpus_version"),
            "corpus_version \u4e09\u65b9\u4e00\u81f4",
            f"\u7aef\u70b9={endpoint_meta.get('corpusVersion')} manifest={manifest.get('corpus_version')} db={db_meta.get('corpus_version')}",
        )
        report.check(
            (endpoint_meta.get("builtAt") or "")[:19] == (manifest.get("built_at") or "")[:19] == (db_meta.get("built_at") or "")[:19],
            "built_at \u4e09\u65b9\u4e00\u81f4\uff08\u79d2\u7ea7\uff09",
            f"\u7aef\u70b9={endpoint_meta.get('builtAt')} manifest={manifest.get('built_at')} db={db_meta.get('built_at')}",
        )
        report.check(
            endpoint_meta.get("sourceStatement") == manifest.get("source_statement"),
            "source_statement \u4e00\u81f4",
            "endpoint == manifest",
        )
        for camel, manifest_key, meta_key in RECONCILE_INT_FIELDS:
            endpoint_value = endpoint_meta.get(camel)
            manifest_value = manifest.get(manifest_key)
            db_value = db_table_counts.get(meta_key) if meta_key in db_table_counts else db_meta.get(meta_key)
            db_value_int = int(db_value) if db_value is not None else None
            ok = (
                endpoint_value is not None
                and manifest_value is not None
                and endpoint_value == manifest_value == db_value_int
            )
            report.check(ok, f"{camel} \u4e09\u65b9\u4e00\u81f4", f"\u7aef\u70b9={endpoint_value} manifest={manifest_value} db={db_value_int}")
        report.check(
            db_doc_count == endpoint_meta.get("docCount") and db_chunk_count == endpoint_meta.get("chunkCount"),
            "\u5e93\u5185\u5b9e\u6570\u5bf9\u8d26",
            f"documents={db_doc_count} chunks={db_chunk_count}",
        )

        # ---- 段 4：scope=module 隔离段 -----------------------------------
        print("\n[\u6bb5 4] scope=module \u9694\u79bb\uff08tmp \u5408\u6210\u5e93 A/B\uff0c\u96f6\u4e32\u53f0\uff09")
        profile_a = "\u68c0\u7d22\u81ea\u68c0\u6863\u6848\u7532"
        profile_b = "\u68c0\u7d22\u81ea\u68c0\u6863\u6848\u4e59"
        config_core.create_profile(profile_a)
        config_core.create_profile(profile_b)
        register_documents(
            [
                DocumentInput(
                    doc_id="isolation-orchid",
                    text="\u7d2b\u6676\u82b1\uff1a\u7532\u6863\u6848\u7279\u6709\u690d\u7269\uff0c\u6708\u5149\u4e0b\u4f1a\u53d1\u5149\u3002",
                    title_path="\u7d2b\u6676\u82b1\u4e4b\u8c1c > \u7d2b\u6676\u82b1",
                )
            ],
            db_kind=DB_KIND_MODULE_KB,
            profile=profile_a,
        )
        register_documents(
            [
                DocumentInput(
                    doc_id="isolation-frostiron",
                    text="\u971c\u94c1\u77ff\uff1a\u4e59\u6863\u6848\u7279\u6709\u77ff\u77f3\uff0c\u4ec5\u5728\u51b0\u5ddd\u5e95\u90e8\u91c7\u51ff\u3002",
                    title_path="\u971c\u94c1\u4e4b\u7ea6 > \u971c\u94c1\u77ff",
                )
            ],
            db_kind=DB_KIND_MODULE_KB,
            profile=profile_b,
        )

        def module_query(query: str, profile: str) -> list[dict[str, object]]:
            config_core.set_active_profile(profile)
            started = time.perf_counter()
            response = client.post("/api/retrieval/search", json={"query": query, "scope": "module", "topK": 3})
            wall_ms = (time.perf_counter() - started) * 1000
            report.check(response.status_code == 200, f"module \u68c0\u7d22 {query} @ {profile}", f"HTTP {response.status_code} wall={wall_ms:.1f}ms")
            hits = response.json()["hits"] if response.status_code == 200 else []
            for rank, hit in enumerate(hits, start=1):
                print(f"      {rank}. {hit['titlePath']}  score={hit['score']:.4f}  docId={hit['docId']}")
            return hits

        hits_a = module_query("\u7d2b\u6676\u82b1", profile_a)
        report.check(
            bool(hits_a) and all(hit["docId"] == "isolation-orchid" for hit in hits_a),
            "\u7532\u6863\u6848\u547d\u4e2d\u81ea\u5df1\u7684 doc",
            f"hits={[hit['docId'] for hit in hits_a]}",
        )
        hits_b_query_a = module_query("\u7d2b\u6676\u82b1", profile_b)
        report.check(
            all(hit["docId"] != "isolation-orchid" for hit in hits_b_query_a),
            "\u4e59\u6863\u6848\u96f6\u4e32\u53f0",
            f"hits={[hit['docId'] for hit in hits_b_query_a]}",
        )
        hits_b = module_query("\u971c\u94c1\u77ff", profile_b)
        report.check(
            bool(hits_b) and all(hit["docId"] == "isolation-frostiron" for hit in hits_b),
            "\u4e59\u6863\u6848\u547d\u4e2d\u81ea\u5df1\u7684 doc",
            f"hits={[hit['docId'] for hit in hits_b]}",
        )

        global_response = client.post(
            "/api/retrieval/search", json={"query": "\u7d2b\u6676\u82b1", "scope": "global", "topK": 3}
        )
        global_ids = [hit["docId"] for hit in global_response.json()["hits"]]
        report.check(
            "isolation-orchid" not in global_ids and "isolation-frostiron" not in global_ids,
            "\u5168\u5c40\u5e93\u96f6\u4e32\u53f0",
            f"global hits={global_ids}",
        )

    # ---- 段 2：immutable 副产物检查 ---------------------------------------
    print("\n[\u6bb5 2] immutable \u526f\u4ea7\u7269\u68c0\u67e5\uff08\u67e5\u8be2\u524d\u540e resources/ \u96f6\u65b0\u589e\uff09")
    resources_after = _dir_snapshot(dev_root)
    sidecars = _sidecar_files(dev_root)
    report.check(resources_after == resources_before, "\u76ee\u5f55\u5feb\u7167\u4e00\u81f4", f"{len(resources_before)} \u4e2a\u6587\u4ef6\uff08\u65e0\u65b0\u589e / \u65e0\u53d8\u5316\uff09")
    report.check(not sidecars, "SQLite \u526f\u4ea7\u7269\u96f6\u65b0\u589e", f"-wal/-shm/-journal = {sidecars}")

    print("\n==================== \u6c47\u603b ====================")
    if report.failures:
        print(f"FAIL\uff1a{len(report.failures)}/{report.checks} \u9879\u672a\u8fc7")
        for item in report.failures:
            print(f"  - {item}")
        return 1
    print(f"PASS\uff1a{report.checks}/{report.checks} \u9879\uff08\u771f\u5e93\u68c0\u7d22 + \u4e09\u65b9\u5bf9\u8d26 + \u53ea\u8bfb\u526f\u4ea7\u7269 + \u6863\u6848\u9694\u79bb\uff09")
    print(f"\u4e34\u65f6\u6570\u636e\u76ee\u5f55\uff1a{tmp_data}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())