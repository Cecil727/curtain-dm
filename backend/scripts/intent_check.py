"""D4R2 意图路由 + alias 精确命中通道 + spell_meta 列举分支验收自检（in-process，⛔ 不起服务）。

覆盖任务卡验收资产四段（逐条打印 PASS/FAIL，任一失败 exit 1）：

0. **环境与资产定位**：``CURTAIN_RESOURCES_DIR`` 显式指向仓库 ``resources/``（⛔ 不靠隐式推断）、
   真全局库在位、临时数据目录落 ``.cache/``（已 gitignore）；
1. **alias 归一与通道**：「酸液飞溅」与「Acid Splash」归一到同一目标；
   「扔火球的射程有多远」alias 通道命中「火球术」且总控台检索链 Top-3 含火球术页
   （D4R1 WARN 观察项销账）；
2. **spell_meta 列举 SQL 真库断言**：环阶=3 + 职业=法师 → 行数 > 0 且**每行字段符合过滤条件**；
   另附学派后缀归一、非法取值零命中、德鲁伊全环截断三态；
3. **意图分类 JSON 解析纯函数**：合法样本 / 非法 intent / 坏 JSON / spellFilter 越权 → 各归各路
   （⛔ 本段不调 LLM；真 Key 分类实测归监督方 L1）；
4. **immutable 零副产物**：全部查询前后 ``resources/`` 零新增 / 零变化、``-wal/-shm/-journal`` 为空。

⛔ 全程只读真库；⛔ 不写仓库 ``resources/``；临时数据目录落在 ``.cache/``（跑完保留供人工复核）。

用法（仓库根，venv python 直启）::

    backend\\.venv\\Scripts\\python.exe backend/scripts/intent_check.py
"""

from __future__ import annotations

import argparse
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
from app.core.console import chat as chat_core  # noqa: E402
from app.core.console import corpus_assets, entities, intent, knowledge  # noqa: E402
from app.db import DB_KIND_GLOBAL_CORPUS, db_connect, get_corpus_meta  # noqa: E402

#: 验收锚点查询（任务卡原文）
SYNONYM_ZH = "酸液飞溅"
SYNONYM_EN = "Acid Splash"
STEM_QUERY = "扔火球的射程有多远"

#: 火球术目标页（真库 alias_table 实测：玩家手册2024/法术详述/3环.htm）
FIREBALL_REL = "玩家手册2024/法术详述/3环.htm"

#: 列举分支代表查询（任务卡举例：环阶=3 + 职业=法师）
LISTING_LEVEL = 3
LISTING_CLASS = "法师"

#: 解析纯函数样本（合法 / 越权 / 非法 intent / 坏 JSON）
PARSE_SAMPLES: list[tuple[str, str, str]] = [
    ("合法样本（dictionary + spellFilter）", '{"intent": "dictionary", "spellFilter": {"level": 3, "class": "法师", "school": null}}', "dictionary"),
    ("spellFilter 越权（intent=audio 应忽略筛选，⛔ 不降级）", '{"intent": "audio", "spellFilter": {"level": 3}}', "audio"),
    ("非法 intent", '{"intent": "查规则"}', "fallback"),
    ("坏 JSON", "我想想……应该是查规则", "fallback"),
]

_SIDECAR_SUFFIXES: tuple[str, ...] = ("-wal", "-shm", "-journal")


class _Report:
    """极简 PASS/FAIL 收集器（与 retrieval_check.py 同形态）。"""

    def __init__(self) -> None:
        self.failures: list[str] = []
        self.checks = 0

    def check(self, ok: bool, label: str, detail: str) -> None:
        self.checks += 1
        print(f"  {'PASS' if ok else 'FAIL'} {label}：{detail}")
        if not ok:
            self.failures.append(f"{label}：{detail}")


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


def _section_alias(report: _Report, corpus_version: str) -> None:
    print("\n[段 1] alias 实体归一与精确命中通道（真库 alias_table 5002 行）")
    zh_matches = entities.resolve_entities(SYNONYM_ZH)
    en_matches = entities.resolve_entities(SYNONYM_EN)
    zh_targets = [item.target_key for item in zh_matches]
    en_targets = [item.target_key for item in en_matches]
    report.check(
        bool(zh_targets) and zh_targets == en_targets,
        f"归一同一目标：{SYNONYM_ZH} / {SYNONYM_EN}",
        f"目标={zh_targets}",
    )

    started = time.perf_counter()
    stem_entities = entities.resolve_entities(STEM_QUERY)
    stem_ms = (time.perf_counter() - started) * 1000
    top_alias = stem_entities[0].zh_name if stem_entities else "（无）"
    report.check(
        top_alias == "火球术",
        f"alias 通道命中火球术：{STEM_QUERY}",
        f"首位实体={top_alias} 实体数={len(stem_entities)} wall={stem_ms:.1f}ms",
    )

    fireball_doc_id = entities.doc_id_for_rel_path(corpus_version, FIREBALL_REL)
    started = time.perf_counter()
    console_knowledge = knowledge.search_console_knowledge(
        STEM_QUERY, profile=None, top_k=3
    )
    chain_ms = (time.perf_counter() - started) * 1000
    hits = console_knowledge.hits
    hit_dump = [f"{hit.title_path}[{hit.channel}]" for hit in hits]
    report.check(
        any(hit.doc_id == fireball_doc_id for hit in hits),
        "console 检索链 Top-3 含火球术页",
        f"目标 docId={fireball_doc_id[:12]}… hits={hit_dump} wall={chain_ms:.1f}ms",
    )
    report.check(
        any(hit.channel == "alias" for hit in hits),
        "alias 通道块进入合并结果（channel=alias）",
        f"channels={[hit.channel for hit in hits]}",
    )
    context = knowledge.build_console_context(console_knowledge, profile=None)
    report.check(
        "火球术" in context and "150" in context,
        "上下文含火球术词条正文",
        f"context 长度={len(context)} 字",
    )
    for rank, hit in enumerate(hits, start=1):
        print(
            f"      {rank}. {hit.title_path}  score={hit.score:.5f}"
            f"  [{hit.channel}]  scope={hit.scope}  docId={hit.doc_id[:12]}…"
        )


def _section_spell_listing(report: _Report) -> None:
    print("\n[段 2] spell_meta 列举型 SQL（真库结构表 1220 行）")
    started = time.perf_counter()
    listing = knowledge.search_spell_listing(
        intent.SpellFilter(level=LISTING_LEVEL, class_name=LISTING_CLASS)
    )
    wall_ms = (time.perf_counter() - started) * 1000
    report.check(
        listing.total > 0,
        f"环阶={LISTING_LEVEL} + 职业={LISTING_CLASS} 行数 > 0",
        f"total={listing.total} shown={listing.shown} wall={wall_ms:.1f}ms",
    )
    expected_level = knowledge.SPELL_LEVEL_LABELS[LISTING_LEVEL]
    expected_abbr = knowledge.SPELL_CLASS_ABBREVIATIONS[LISTING_CLASS]
    violations = [
        row.zh_name
        for row in listing.rows
        if row.level != expected_level or f" {expected_abbr} " not in f" {row.classes} "
    ]
    report.check(
        not violations,
        "每一行都符合过滤条件（环阶 / 职业缩写整词匹配）",
        f"违规行={violations[:5]} 共 {len(violations)} 条",
    )
    report.check(
        all(
            row.zh_name and row.level and row.school and row.casting_time and row.source_book
            for row in listing.rows
        ),
        "每行字段齐全（法术名 / 环阶 / 学派 / 施法时间 / 来源书代码）",
        f"样例行：{listing.rows[0].zh_name}｜{listing.rows[0].level}｜{listing.rows[0].school}"
        f"｜{listing.rows[0].casting_time}｜{listing.rows[0].source_book}",
    )
    report.check(
        listing.filter_text == f"环阶={expected_level}、职业={LISTING_CLASS}"
        and "《5E万法大全》法术属性表" in listing.context,
        "上下文头带来源与筛选条件（references 为空数组，来源已注在上下文内）",
        f"filter={listing.filter_text}",
    )
    fireball_rows = [row for row in listing.rows if row.zh_name == "火球术"]
    report.check(
        bool(fireball_rows),
        "列举结果包含火球术（按 zh_name 校验）",
        f"火球术行数={len(fireball_rows)} 环阶={fireball_rows[0].level if fireball_rows else '无'}",
    )

    normalized = knowledge.search_spell_listing(intent.SpellFilter(school="塑能系"))
    report.check(
        normalized.total > 0 and all(row.school == "塑能" for row in normalized.rows),
        "学派后缀归一（塑能系 → 塑能）",
        f"total={normalized.total}",
    )
    invalid = knowledge.search_spell_listing(intent.SpellFilter(level=12))
    report.check(
        invalid.total == 0 and "无法执行" in invalid.context,
        "非法筛选值显式零命中（⛔ 不静默忽略约束）",
        invalid.context.splitlines()[1][:60],
    )
    truncated = knowledge.search_spell_listing(intent.SpellFilter(class_name="德鲁伊"))
    report.check(
        truncated.total > truncated.shown == knowledge.MAX_SPELL_LISTING_ROWS,
        "超长结果集按上限截断并显式标注",
        f"total={truncated.total} shown={truncated.shown} 上限={knowledge.MAX_SPELL_LISTING_ROWS}",
    )


def _section_parse(report: _Report) -> None:
    print("\n[段 3] 意图分类 JSON 解析纯函数（⛔ 不调 LLM）")
    for label, raw, expected in PARSE_SAMPLES:
        decision = intent.parse_intent_decision(raw)
        detail = f"intent={decision.intent} spellFilter={None if decision.spell_filter is None else decision.spell_filter.to_payload()}"
        if decision.degraded:
            detail += f" 降级原因={decision.degraded_reason}"
        report.check(decision.intent == expected, label, detail)

    illegal = intent.parse_intent_decision('{"intent": "dictionary", "spellFilter": {"level": "3"}}')
    report.check(
        illegal.intent == intent.INTENT_FALLBACK and illegal.degraded,
        "不合契约（level 非整数）→ fallback + 降级标记",
        f"intent={illegal.intent} 原因={illegal.degraded_reason}",
    )
    legal = intent.parse_intent_decision(
        '{"intent": "dictionary", "spellFilter": {"level": 3, "class": "法师", "school": null}}'
    )
    report.check(
        legal.spell_filter is not None and legal.spell_filter.level == 3 and not legal.degraded,
        "合法样本全字段解析（level=3 / class=法师 / school=null）",
        f"spellFilter={legal.spell_filter.to_payload() if legal.spell_filter else None}",
    )
    overreach = intent.parse_intent_decision('{"intent": "combat", "spellFilter": {"level": 3}}')
    report.check(
        overreach.intent == intent.INTENT_COMBAT
        and overreach.spell_filter is None
        and not overreach.degraded,
        "spellFilter 越权（intent=combat）→ 忽略筛选且 ⛔ 不降级",
        f"intent={overreach.intent} spellFilter={overreach.spell_filter} degraded={overreach.degraded}",
    )
    print(
        "  占位路中文提示（不调 LLM 正文，直接 done）："
        + "；".join(
            f"{name}={text}" for name, text in sorted(chat_core.PLACEHOLDER_MESSAGES.items())
        )
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="D4R2 意图路由 + alias 通道 + spell_meta 列举自检")
    parser.add_argument(
        "--data-dir",
        default=None,
        help="临时数据目录（默认在 .cache/ 下新建；⛔ 不写仓库 resources/）",
    )
    args = parser.parse_args()

    report = _Report()
    resources_root = _REPO_ROOT / config_core.RESOURCES_DIRNAME
    os.environ[config_core.RESOURCES_DIR_ENV_VAR] = str(resources_root)
    tmp_data = Path(
        args.data_dir
        or tempfile.mkdtemp(prefix="d4r2-intent-check-", dir=str(_REPO_ROOT / ".cache"))
    )
    tmp_data.mkdir(parents=True, exist_ok=True)
    os.environ[config_core.DATA_DIR_ENV_VAR] = str(tmp_data)

    print("[段 0] 环境与资产定位")
    report.check(
        config_core.resolve_resources_root() == resources_root,
        "CURTAIN_RESOURCES_DIR 显式注入",
        f"{config_core.RESOURCES_DIR_ENV_VAR}={resources_root}",
    )
    real_db = knowledge.global_corpus_path()
    report.check(real_db.is_file(), "真全局库在位", f"{real_db}（{real_db.stat().st_size / 1e6:.1f}MB）")
    report.check(
        config_core.get_data_dir() == tmp_data,
        "临时数据目录（CURTAIN_DATA_DIR 覆盖，⛔ 不落 backend/.userdata）",
        str(tmp_data),
    )
    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        corpus_version = get_corpus_meta(conn).get("corpus_version", "")
    manifest = corpus_assets.read_corpus_assets()
    report.check(
        bool(corpus_version) and corpus_version == manifest.corpus_version,
        "corpus_version 与 manifest 一致（doc_id 口径基准）",
        f"{corpus_version}",
    )

    resources_before = _dir_snapshot(resources_root)
    _section_alias(report, corpus_version)
    _section_spell_listing(report)
    _section_parse(report)

    print("\n[段 4] immutable 副产物检查（查询前后 resources/ 零新增）")
    resources_after = _dir_snapshot(resources_root)
    sidecars = _sidecar_files(resources_root)
    report.check(
        resources_after == resources_before,
        "目录快照一致",
        f"{len(resources_before)} 个文件（无新增 / 无变化）",
    )
    report.check(not sidecars, "SQLite 副产物零新增", f"-wal/-shm/-journal = {sidecars}")

    print("\n==================== 汇总 ====================")
    if report.failures:
        print(f"FAIL：{len(report.failures)}/{report.checks} 项未过")
        for item in report.failures:
            print(f"  - {item}")
        return 1
    print(
        f"PASS：{report.checks}/{report.checks} 项"
        "（alias 归一 + 精确命中通道 + spell_meta 列举 + 意图解析 + immutable 零副产物）"
    )
    print(f"临时数据目录：{tmp_data}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())