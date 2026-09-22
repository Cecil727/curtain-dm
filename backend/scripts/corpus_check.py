"""D3-R2 不全书加工管线产物验收（排期 R2 验收门，一次性脚本，⛔ 不起服务、自然退出）。

输入 = 构建产物目录（``resources/corpus-gpl/`` 或 ``--limit`` 小样目录）。
八段断言链（逐条打印 + exit 0/1）：

1. 抽样检索「火球术」「借机攻击」「酸液飞溅」+ 3 条口语化变体，Top-3 命中目标
   条目（打印 title_path + score + 命中通道）；
2. ``alias_table`` 行数 ≥ ``--min-alias``（全量硬门槛 4500，勘察参照 5061）；
3. ``spell_meta`` 行数 ≥ ``--min-spell``（全量硬门槛 900，勘察参照 937）且字段齐
   （环级 / 学派 / 职业 / 成分 / 来源书）；
4. ``nav_edges`` > 0；
5. 「酸液飞溅」与「Acid Splash」在 ``alias_table`` 归一到同一目标（路径 + 锚点）；
6. ``速查/资源简写.htm`` 存在于向量库（0 链接纯内容页反例保留断言）；
7. ``corpus_meta`` 字段完整（版本号 / 条目数 / 构建时间 / 来源声明 / chunk 总数 /
   导航分流数），并与 manifest.json 对账；
8. 单查询检索计时（毫秒级，阈值 1000ms）。

双门槛设计（申报）：默认全量硬门槛；``--sample`` = 小样干跑模式——量级类断言
（②③④⑥）与检索命中（①）降级为 WARN（打印不判失败，小样三表本就为 0、语料
仅百文件属正常），结构 / corpus_meta / 计时保持硬断言，用于在小样产物上自证
脚本逻辑正确。⛔ 不为迁就小样把硬门槛默认值写宽。

用法::

    backend\\.venv\\Scripts\\python.exe backend/scripts/corpus_check.py <产物目录> [--sample]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

_BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_BACKEND_DIR))

from app.core import config as config_core  # noqa: E402
from app.core.rag import search  # noqa: E402
from app.db import (  # noqa: E402
    ALIAS_TABLE,
    CORPUS_META_TABLE,
    DB_KIND_GLOBAL_CORPUS,
    NAV_EDGES_TABLE,
    SPELL_META_TABLE,
    db_connect,
    get_corpus_meta,
)

#: (查询, 目标关键词, 意图说明)
QUERIES: list[tuple[str, str, str]] = [
    ("火球术", "火球术", "精确名"),
    ("借机攻击", "借机攻击", "精确名"),
    ("酸液飞溅", "酸液飞溅", "精确名"),
    ("离开敌人身边会触发什么攻击", "借机攻击", "口语化近义"),
    ("火球术的射程是多少", "火球术", "属性追问"),
    ("往敌人身上泼酸的戏法", "酸液飞溅", "口语化变体"),
]

#: corpus_meta 必填字段（版本号/条目数/构建时间/来源声明/chunk 总数/导航分流数）
REQUIRED_META_KEYS: tuple[str, ...] = (
    "corpus_version",
    "doc_count",
    "chunk_count",
    "built_at",
    "source_statement",
    "nav_page_count",
)

#: 单查询计时硬阈值（毫秒；「毫秒级返回」验收口径）
QUERY_WALL_LIMIT_MS: float = 1000.0


def main() -> int:
    parser = argparse.ArgumentParser(description="D3-R2 不全书加工产物验收自检")
    parser.add_argument("product", help="构建产物目录（如 resources/corpus-gpl）")
    parser.add_argument(
        "--sample",
        action="store_true",
        help="小样干跑模式：量级/检索断言降级为 WARN（结构/meta/计时仍硬断言）",
    )
    parser.add_argument("--min-alias", type=int, default=4500, help="alias_table 行数下限")
    parser.add_argument("--min-spell", type=int, default=900, help="spell_meta 行数下限")
    args = parser.parse_args()

    product = Path(args.product).resolve()
    failures: list[str] = []
    warnings: list[str] = []

    def check(ok: bool, label: str, detail: str, *, soft: bool = False) -> None:
        mark = "PASS" if ok else ("WARN" if soft else "FAIL")
        print(f"  {mark} {label}：{detail}")
        if not ok:
            (warnings if soft else failures).append(f"{label}：{detail}")

    def gate(section_soft: bool) -> bool:
        """小样模式下量级/检索段降级（结构/meta/计时永不降级）。"""
        return section_soft and args.sample

    # ---- 段 0：产物结构（六件套） ----------------------------------------
    print(f"[结构] 产物目录：{product}")
    db_file = product / "db" / "corpus-global.db"
    for rel, label in (
        ("db/corpus-global.db", "索引库"),
        ("manifest.json", "manifest"),
        ("LICENSE.gpl-3.0.txt", "GPL-3.0 许可证文本"),
        ("SOURCES.md", "来源声明"),
        ("text", "清洗文本树"),
    ):
        check((product / rel).exists(), f"六件套/{label}", rel)
    if not db_file.is_file():
        print("产物库缺失，无法继续。")
        return 1

    import os

    os.environ[config_core.DATA_DIR_ENV_VAR] = str(product)

    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        # ---- 段 7 前置：corpus_meta（结构硬断言，先行读出供对账） ----------
        print("\n[corpus_meta] 字段完整性")
        meta = get_corpus_meta(conn)
        for key in REQUIRED_META_KEYS:
            check(bool(meta.get(key)), f"corpus_meta.{key}", meta.get(key, "<缺失>"))
        manifest = json.loads(
            (product / "manifest.json").read_text(encoding="utf-8")
        ) if (product / "manifest.json").is_file() else {}
        doc_count_db = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        chunk_count_db = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        check(
            int(meta.get("doc_count", -1)) == doc_count_db,
            "doc_count 对账",
            f"corpus_meta={meta.get('doc_count')} 库内={doc_count_db}",
        )
        check(
            int(meta.get("chunk_count", -1)) == chunk_count_db,
            "chunk_count 对账",
            f"corpus_meta={meta.get('chunk_count')} 库内={chunk_count_db}",
        )
        if manifest:
            check(
                int(manifest.get("doc_count", -1)) == doc_count_db,
                "manifest 对账",
                f"manifest.doc_count={manifest.get('doc_count')} 库内={doc_count_db}",
            )

        # ---- 段 1：抽样检索 ------------------------------------------------
        print("\n[检索] 6 条查询逐条验收（目标：Top-3 内含目标条目）")
        stage_ms: list[float] = []
        for query, target, intent in QUERIES:
            t0 = time.perf_counter()
            hits = search(query, db_kind=DB_KIND_GLOBAL_CORPUS, top_k=3)
            wall_ms = (time.perf_counter() - t0) * 1000
            stage_ms.append(wall_ms)
            hit_ok = any(
                target in (h.title_path or "") or target in h.content for h in hits
            )
            check(
                hit_ok,
                f"检索[{intent}] {query}",
                f"目标「{target}」{'命中' if hit_ok else '未命中'} wall={wall_ms:.1f}ms",
                soft=gate(True),
            )
            for rank, hit in enumerate(hits, start=1):
                channels = "+".join(sorted(hit.channels))
                print(
                    f"      {rank}. {hit.title_path}  score={hit.score:.4f}  [{channels}]"
                )

        # ---- 段 8：单查询计时 ----------------------------------------------
        avg_ms = sum(stage_ms) / len(stage_ms)
        check(
            avg_ms < QUERY_WALL_LIMIT_MS,
            "单查询计时",
            f"均值 {avg_ms:.1f}ms（上限 {QUERY_WALL_LIMIT_MS:.0f}ms，含查询嵌入）",
        )

        # ---- 段 2：alias_table ---------------------------------------------
        alias_count = conn.execute(f"SELECT COUNT(*) FROM {ALIAS_TABLE}").fetchone()[0]
        check(
            alias_count >= args.min_alias,
            "alias_table 量级",
            f"{alias_count} 行（下限 {args.min_alias}，勘察参照 5061）",
            soft=gate(True),
        )

        # ---- 段 3：spell_meta ------------------------------------------------
        spell_count = conn.execute(f"SELECT COUNT(*) FROM {SPELL_META_TABLE}").fetchone()[0]
        check(
            spell_count >= args.min_spell,
            "spell_meta 量级",
            f"{spell_count} 行（下限 {args.min_spell}，勘察参照 937）",
            soft=gate(True),
        )
        null_fields = conn.execute(
            f"SELECT COUNT(*) FROM {SPELL_META_TABLE} "
            f"WHERE level IS NULL OR school IS NULL OR classes IS NULL "
            f"OR source_book IS NULL"
        ).fetchone()[0]
        check(
            null_fields == 0,
            "spell_meta 字段齐",
            f"环级/学派/职业/来源书缺失行 = {null_fields}",
            soft=gate(True),
        )
        comp = conn.execute(
            f"SELECT SUM(component_verbal), SUM(component_somatic), "
            f"SUM(component_material) FROM {SPELL_META_TABLE}"
        ).fetchone()
        print(f"      成分统计：V={comp[0] or 0} S={comp[1] or 0} M={comp[2] or 0}")

        # ---- 段 4：nav_edges -------------------------------------------------
        edge_count = conn.execute(f"SELECT COUNT(*) FROM {NAV_EDGES_TABLE}").fetchone()[0]
        check(
            edge_count > 0,
            "nav_edges",
            f"{edge_count} 条跳转边",
            soft=gate(True),
        )

        # ---- 段 5：别名归一 --------------------------------------------------
        zh_targets = {
            (row[0], row[1])
            for row in conn.execute(
                f"SELECT target_rel_path, anchor FROM {ALIAS_TABLE} WHERE zh_name = ?",
                ("酸液飞溅",),
            ).fetchall()
        }
        en_targets = {
            (row[0], row[1])
            for row in conn.execute(
                f"SELECT target_rel_path, anchor FROM {ALIAS_TABLE} WHERE en_name = ?",
                ("Acid Splash",),
            ).fetchall()
        }
        unified = zh_targets & en_targets
        check(
            bool(unified),
            "别名归一",
            f"「酸液飞溅」{len(zh_targets)} 条 / 「Acid Splash」{len(en_targets)} 条"
            f" → 共同目标 {sorted(unified) if unified else '∅'}",
            soft=gate(True),
        )

        # ---- 段 6：资源简写反例保留 ------------------------------------------
        abbrev_docs = conn.execute(
            "SELECT COUNT(*) FROM documents WHERE meta LIKE '%速查/资源简写.htm%'"
        ).fetchone()[0]
        check(
            abbrev_docs == 1,
            "资源简写保留",
            f"速查/资源简写.htm 在向量库中文档数 = {abbrev_docs}（0 链接纯内容页）",
            soft=gate(True),
        )

    # ---- 汇总 ---------------------------------------------------------------
    print("\n" + "=" * 60)
    if warnings:
        print(f"WARN {len(warnings)} 项（小样模式容忍）：")
        for item in warnings:
            print(f"  - {item}")
    if failures:
        print(f"自检失败 {len(failures)} 项：")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("CORPUS_CHECK 全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
