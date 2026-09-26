"""D4R2：alias 实体归一 / alias 通道取块 / spell_meta 列举型 SQL 分支。

本文件用 **hermetic 合成全局库**（``data_dir`` = 构建期 staging 分支，可写）断言规则细节；
真库（``resources/corpus-gpl/db/corpus-global.db``）的验收断言在 ``scripts/intent_check.py``。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.console import entities, intent, knowledge
from app.core.rag.store import DocumentInput, register_documents
from app.db import (
    DB_KIND_GLOBAL_CORPUS,
    AliasEntry,
    SpellMetaEntry,
    db_connect,
    ensure_corpus_asset_tables,
    insert_aliases,
    insert_spell_meta,
    set_corpus_meta,
)

pytestmark = pytest.mark.usefixtures("data_dir")

#: 合成语料版本（doc_id = sha1(版本 + rel_path)，与真库同口径）
SYNTH_VERSION = "synth-d4r2-v1"

#: 合成聚合页路径（模拟真库「玩家手册2024/法术详述/0环.htm」形态）
PHB24_REL = "玩家手册2024/法术详述/0环.htm"
LEGACY_REL = "玩家手册/魔法/法术详述/戏法.html"

#: 合成聚合页正文（>400 字 → 走标题切块；两条词条各成一块，块首行 = 词条名）
PHB24_TEXT = (
    "## 酸液飞溅｜Acid Splash\n"
    "塑能 戏法（术士、法师、奇械师）\n"
    "施法时间：动作\n施法距离：60 尺\n法术成分：V、S\n持续时间：立即\n"
    "你掷出一枚酸液球，命中目标后造成强酸伤害，并在其下个回合结束时再次造成伤害。\n"
    "本段为合成测试文本，仅用于把该词条撑到切块阈值以上并固定块序，\n"
    "其中的数值与描述均不得作为规则依据，也不对应对任何真实出版物内容。\n"
    "再次重复一段填充文字，使整篇文档长度稳定超过四百字上限。\n"
    "\n"
    "## 剑刃防护｜Blade Ward\n"
    "防护 戏法（吟游诗人、术士、法师）\n"
    "施法时间：动作\n施法距离：自身\n法术成分：V、S\n持续时间：1 轮\n"
    "你在短时间内对武器伤害具备抗性，本段同样是合成测试文本，仅用于切块与锚点断言。\n"
    "填充文字继续拉长第二段，确保两条词条分别落到不同的块上，便于断言锚点优先。\n"
    "第三段填充文字，同样不对应任何真实规则条目或出版物内容。\n"
    "第四段填充文字，用于稳定分块行为与断言可读性。\n"
)



def _doc(rel_path: str, text: str, title_path: str | None = None) -> DocumentInput:
    """按真库口径造一条合成文档（doc_id = sha1(版本 + rel_path)）。"""
    return DocumentInput(
        doc_id=entities.doc_id_for_rel_path(SYNTH_VERSION, rel_path),
        text=text,
        title_path=title_path or rel_path.replace("/", " > "),
    )


def _seed(
    docs: list[DocumentInput],
    *,
    aliases: list[AliasEntry] | None = None,
    spells: list[SpellMetaEntry] | None = None,
    asset_tables: bool = True,
) -> None:
    """建合成全局库：向量三表（register_documents）+ 可选结构化资产表。"""
    if docs:
        register_documents(docs, db_kind=DB_KIND_GLOBAL_CORPUS)
    if not asset_tables:
        return
    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        ensure_corpus_asset_tables(conn)
        set_corpus_meta(conn, {"corpus_version": SYNTH_VERSION})
        if aliases:
            insert_aliases(conn, aliases)
        if spells:
            insert_spell_meta(conn, spells)


def _alias(zh: str, en: str | None, rel_path: str, anchor: str) -> AliasEntry:
    return AliasEntry(
        zh_name=zh,
        en_name=en,
        school=None,
        source_book=None,
        target_rel_path=rel_path,
        anchor=anchor,
        source_rel_path="速查/法术速查/5E万法大全.html",
    )


def _row(row_id: int, zh: str, en: str | None, rel_path: str, anchor: str) -> entities.AliasRow:
    return entities.AliasRow(
        id=row_id,
        zh_name=zh,
        en_name=en,
        school=None,
        source_book=None,
        target_rel_path=rel_path,
        anchor=anchor,
    )


# ---------------------------------------------------------------------------
# 实体归一（别名通道入口）
# ---------------------------------------------------------------------------


def test_synonym_queries_normalize_to_same_target(embedding_model: None) -> None:
    """「酸液飞溅」与「Acid Splash」归一同一目标（拍板 #5 验收锚点 1）。"""
    _seed(
        [_doc(PHB24_REL, PHB24_TEXT), _doc(LEGACY_REL, PHB24_TEXT)],
        aliases=[
            _alias("酸液飞溅", "Acid Splash", PHB24_REL, "Acid_Splash"),
            _alias("酸液飞溅", "Acid Splash", LEGACY_REL, "Acid_Splash"),
        ],
    )

    zh_matches = entities.resolve_entities("酸液飞溅")
    en_matches = entities.resolve_entities("Acid Splash")

    assert zh_matches and en_matches
    assert [item.target_key for item in zh_matches] == [
        item.target_key for item in en_matches
    ]
    assert zh_matches[0].target_rel_path == PHB24_REL
    assert zh_matches[0].anchor == "Acid_Splash"
    assert zh_matches[0].doc_id == entities.doc_id_for_rel_path(SYNTH_VERSION, PHB24_REL)


def test_doc_id_matches_ingest_pipeline() -> None:
    """doc_id 口径与 D3-R2/R3 单点一致（防跨模块漂移）。"""
    from app.core.ingest import doc_id_for

    assert (
        entities.doc_id_for_rel_path(SYNTH_VERSION, PHB24_REL)
        == doc_id_for(SYNTH_VERSION, PHB24_REL)
    )


def test_rank_prefers_longest_direct_match() -> None:
    """主规则：更长的直接包含优先（「延迟爆裂火球」不被「火球」类短名抢走）。"""
    rows = [
        _row(1, "火球术", "Fireball", "a.htm", "Fireball"),
        _row(2, "延迟爆裂火球", "Delayed Blast Fireball", "b.htm", "Delayed_Blast_Fireball"),
        _row(3, "火球项链", "Necklace of Fireballs", "c.htm", "Necklace_of_Fireballs"),
    ]
    picked = entities.rank_alias_rows("延迟爆裂火球", rows)

    assert picked and picked[0].zh_name == "延迟爆裂火球"


def test_rank_stem_fallback_only_when_no_direct_match() -> None:
    """次规则：只在主规则全局零命中时补全词干；有直接命中时 ⛔ 不掺入邻近词条。"""
    rows = [
        _row(1, "火球术", "Fireball", "a.htm", "Fireball"),
        _row(2, "火球项链", "Necklace of Fireballs", "c.htm", "Necklace_of_Fireballs"),
    ]

    stemmed = entities.rank_alias_rows("扔火球的射程有多远", rows)
    assert [item.zh_name for item in stemmed] == ["火球术", "火球项链"]

    direct = entities.rank_alias_rows("火球术的射程", rows)
    assert [item.zh_name for item in direct] == ["火球术"]


def test_rank_ignores_single_char_alias_and_caps_entities() -> None:
    """长度 1 的别名不入通道；命中的多目标按上限截断。"""
    rows = [_row(index, "猿", "Ape", f"{index}.htm", "Ape") for index in range(1, 3)]
    assert entities.rank_alias_rows("猿", rows) == []

    many = [
        _row(index, "祝福术", "Bless", f"{index}.htm", f"Bless_{index}")
        for index in range(1, 6)
    ]
    assert len(entities.rank_alias_rows("祝福术", many)) == entities.MAX_ENTITIES


def test_resolve_entities_without_alias_asset_is_empty(embedding_model: None) -> None:
    """库内无 alias_table / corpus_meta（合成测试库形态）→ 合法空命中，⛔ 不抛错。"""
    _seed([_doc(PHB24_REL, PHB24_TEXT)], asset_tables=False)

    assert entities.resolve_entities("酸液飞溅") == []


# ---------------------------------------------------------------------------
# alias 通道取块
# ---------------------------------------------------------------------------


def test_alias_channel_prefers_anchor_block(embedding_model: None) -> None:
    """含锚点标题的块优先；通道 = alias；titlePath 到锚点级（块级 heading_path）。"""
    _seed(
        [_doc(PHB24_REL, PHB24_TEXT)],
        aliases=[_alias("剑刃防护", "Blade Ward", PHB24_REL, "Blade_Ward")],
    )
    resolved = entities.resolve_entities("剑刃防护")
    hits = entities.alias_channel_hits(resolved)

    assert len(hits) == 1
    hit = hits[0]
    assert hit.channels == frozenset({entities.ALIAS_CHANNEL})
    assert hit.ordinal == 1, "第二条词条（剑刃防护）应在第 1 块"
    assert "剑刃防护" in hit.content
    assert hit.title_path is not None and "剑刃防护" in hit.title_path
    assert hit.score == entities.ALIAS_CHANNEL_SCORE


def test_alias_channel_falls_back_to_first_block(embedding_model: None) -> None:
    """目标 doc 存在但块标题不含词条名 → 退该 doc 序号最小的块（仍是同一目标页）。"""
    _seed([_doc(PHB24_REL, PHB24_TEXT)])
    entity = entities.EntityMatch(
        alias="无关词条",
        zh_name="无关词条",
        en_name=None,
        school=None,
        target_rel_path=PHB24_REL,
        anchor="Nope",
        doc_id=entities.doc_id_for_rel_path(SYNTH_VERSION, PHB24_REL),
    )

    hits = entities.alias_channel_hits([entity])

    assert len(hits) == 1
    assert hits[0].ordinal == 0


def test_alias_channel_skips_missing_target_doc(
    embedding_model: None, caplog: pytest.LogCaptureFixture
) -> None:
    """目标 doc 在向量库查无（资产不一致）→ 显式跳过 + logger.warning，⛔ 不抛给用户。"""
    _seed([_doc(PHB24_REL, PHB24_TEXT)])
    entity = entities.EntityMatch(
        alias="幽灵词条",
        zh_name="幽灵词条",
        en_name=None,
        school=None,
        target_rel_path="不存在的书/不存在页.htm",
        anchor="Ghost",
        doc_id=entities.doc_id_for_rel_path(SYNTH_VERSION, "不存在的书/不存在页.htm"),
    )

    with caplog.at_level("WARNING"):
        hits = entities.alias_channel_hits([entity])

    assert hits == []
    assert any("alias 目标块缺失" in record.getMessage() for record in caplog.records)


def test_console_chain_reports_alias_channel(embedding_model: None) -> None:
    """总控台检索链：alias 命中块带 channel=alias 且进入合并结果（Top-K 内）。"""
    _seed(
        [_doc(PHB24_REL, PHB24_TEXT)],
        aliases=[_alias("酸液飞溅", "Acid Splash", PHB24_REL, "Acid_Splash")],
    )

    console_knowledge = knowledge.search_console_knowledge(
        "酸液飞溅", profile=None, top_k=3
    )

    alias_hits = [hit for hit in console_knowledge.hits if hit.channel == "alias"]
    assert alias_hits, "alias 通道命中必须进入合并结果"
    assert alias_hits[0].scope == "global"
    assert alias_hits[0].doc_id == entities.doc_id_for_rel_path(SYNTH_VERSION, PHB24_REL)
    assert console_knowledge.references()[0]["scope"] == "global"


# ---------------------------------------------------------------------------
# spell_meta 列举型 SQL 分支
# ---------------------------------------------------------------------------


def _spell(
    zh: str,
    en: str,
    level: str,
    school: str,
    classes: str,
    *,
    casting_time: str = "动作",
    source_book: str = "PHB24",
) -> SpellMetaEntry:
    return SpellMetaEntry(
        zh_name=zh,
        en_name=en,
        level=level,
        school=school,
        classes=classes,
        casting_time=casting_time,
        component_verbal=True,
        component_somatic=True,
        component_material=False,
        ritual=False,
        concentration=False,
        source_book=source_book,
        target_rel_path=None,
        anchor=None,
        source_rel_path="速查/法术速查/5E万法大全.html",
    )


def _seed_spells() -> None:
    _seed(
        [],
        spells=[
            _spell("火球术", "Fireball", "三环", "塑能", "术 法"),
            _spell("闪现术", "Blink", "三环", "变化", "术 法"),
            _spell("降咒", "Bestow Curse", "三环", "死灵", "牧", casting_time="其他"),
            _spell("魔法伎俩", "Prestidigitation", "戏法", "变化", "诗 术 法 械"),
        ],
    )


def test_spell_listing_filters_and_markdown_fields() -> None:
    """环阶 + 职业过滤命中正确行；每行含法术名 / 环阶 / 学派 / 施法时间 / 来源书。"""
    _seed_spells()

    listing = knowledge.search_spell_listing(
        intent.SpellFilter(level=3, class_name="法师")
    )

    assert listing.total == 2 and listing.shown == 2
    assert {row.zh_name for row in listing.rows} == {"火球术", "闪现术"}
    assert all(row.level == "三环" for row in listing.rows)
    assert all(" 法 " in f" {row.classes} " for row in listing.rows)
    assert "共 2 条" in listing.context
    assert "火球术（Fireball）" in listing.context
    assert "三环 · 塑能" in listing.context
    assert "施法时间：动作" in listing.context
    assert "来源书：PHB24" in listing.context
    assert listing.filter_text == "环阶=三环、职业=法师"


def test_spell_listing_school_suffix_and_abbreviation_input() -> None:
    """学派后缀归一（塑能系 → 塑能）与职业缩写直给（法）都能命中。"""
    _seed_spells()

    normalized = knowledge.search_spell_listing(intent.SpellFilter(school="塑能系"))
    abbreviated = knowledge.search_spell_listing(intent.SpellFilter(class_name="法"))

    assert normalized.total == 1 and normalized.rows[0].zh_name == "火球术"
    assert abbreviated.total == 3


def test_spell_listing_explicit_zero_hits() -> None:
    """不可映射的筛选条件 / 零命中 → 显式说明（⛔ 不静默忽略约束、⛔ 不返回空串）。"""
    _seed_spells()

    unknown_class = knowledge.search_spell_listing(intent.SpellFilter(class_name="召唤师"))
    bad_level = knowledge.search_spell_listing(intent.SpellFilter(level=12))
    no_rows = knowledge.search_spell_listing(
        intent.SpellFilter(level=9, class_name="法师")
    )

    assert unknown_class.total == 0 and "无法执行" in unknown_class.context
    assert bad_level.total == 0 and "0~9" in bad_level.context
    assert no_rows.total == 0 and "没有任何命中" in no_rows.context


def test_spell_listing_missing_table_raises_corpus_error(embedding_model: None) -> None:
    """spell_meta 表缺失（资产不完整）→ CorpusUnavailableError（runner 映射 CORPUS_NOT_FOUND）。"""
    _seed([_doc(PHB24_REL, PHB24_TEXT)], asset_tables=False)

    with pytest.raises(knowledge.CorpusUnavailableError):
        knowledge.search_spell_listing(intent.SpellFilter(level=3))


def test_spell_listing_missing_asset_raises_corpus_error(tmp_path: Path) -> None:
    """全局资产整体缺失 → 同样显式报 CorpusUnavailableError。"""
    with pytest.raises(knowledge.CorpusUnavailableError):
        knowledge.search_spell_listing(intent.SpellFilter(level=3))