"""D7R0.5 包B：合成数据检索增强与旧版本清理验收。"""


import json
import sqlite3
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from app.core import config as config_core
from app.core.console import knowledge
from app.core.ingest import parsers, pipeline
from app.core.rag import retrieval, store
from app.core.rag.chunking import chunk_text
from app.db import fts_search

from app.core.rag.embedding import EMBEDDING_DIM
from app.core.rag.store import VEC_TABLE
from app.db import DB_KIND_MODULE_KB, db_connect, ensure_vector_table, insert_vectors, knn_query, resolve_db_target


def test_vec0_delete_probe(data_dir):
    """B1c-0 前置铁门：vec0 DELETE 后 KNN 不再返回该 rowid。"""
    vector = [0.0] * EMBEDDING_DIM
    resolve_db_target(DB_KIND_MODULE_KB, profile="probe").path.parent.mkdir(parents=True, exist_ok=True)
    with db_connect(DB_KIND_MODULE_KB, profile="probe") as conn:
        ensure_vector_table(conn, VEC_TABLE, EMBEDDING_DIM)
        rowids = insert_vectors(conn, VEC_TABLE, [vector, vector])
        assert {hit.rowid for hit in knn_query(conn, VEC_TABLE, vector, 8)} == set(rowids)
        conn.execute(f"DELETE FROM {VEC_TABLE} WHERE rowid = ?", (rowids[0],))
        assert {hit.rowid for hit in knn_query(conn, VEC_TABLE, vector, 8)} == {rowids[1]}


@pytest.fixture()
def module_db(data_dir, monkeypatch):
    """独立模组库 + 合成向量；检索测试不依赖真件或在线嵌入模型。"""
    profile = "retrieval-test"
    resolve_db_target(DB_KIND_MODULE_KB, profile=profile).path.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(store, "embed_documents", lambda texts: [[0.0] * EMBEDDING_DIM for _ in texts])
    monkeypatch.setattr(retrieval, "embed_query", lambda query: [0.0] * EMBEDDING_DIM)
    return profile


def _register(profile, *documents):
    return store.register_documents(documents, db_kind=DB_KIND_MODULE_KB, profile=profile)


def _document(doc_id, source="alice.txt", module="mod-synth", text="护甲等级 生物数据", title="模组"):
    return store.DocumentInput(
        doc_id=doc_id, text=text, title_path=title,
        meta={"module_id": module, "source_file": source},
    )


def _ids(profile, table, column="rowid"):
    with db_connect(DB_KIND_MODULE_KB, profile=profile) as conn:
        return {row[0] for row in conn.execute(f"SELECT {column} FROM {table}")}


@pytest.mark.parametrize("line", [
    "附录 A：魔法物品", "附录 B：生物数据", "附录 C：地图",
    "第一章：开场", "第12章.终幕", "第二回、归来", "附录1:数据",
])
def test_pdf_heading_positive(line):
    assert parsers.synthesize_pdf_headings(line) == ("## " + line, 1)


@pytest.mark.parametrize("line", [
    "附录 " + "一" * 41, "正文提到附录 B：生物数据", "## 附录 B：生物数据",
    "", "   ",
])
def test_pdf_heading_negative(line):
    assert parsers.synthesize_pdf_headings(line) == (line, 0)


def test_pdf_headings_count_order_and_preservation():
    text = "  原样正文  \r\n  附录 B：生物数据  \r\n\r\n第2章:终幕\n尾行 "
    expected = "  原样正文  \r\n## 附录 B：生物数据\r\n\r\n## 第2章:终幕\n尾行 "
    assert parsers.synthesize_pdf_headings(text) == (expected, 2)


def test_parse_pdf_compacts_then_synthesizes(monkeypatch, tmp_path):
    import pypdf
    pages = [SimpleNamespace(extract_text=lambda: "附录 B：生物数据  \r\n\r\n\r\n护甲等级"),
             SimpleNamespace(extract_text=lambda: None)]
    monkeypatch.setattr(pypdf, "PdfReader", lambda path: SimpleNamespace(pages=pages))
    parsed = parsers.parse_pdf(tmp_path / "synthetic.pdf")
    assert parsed.text == "## 附录 B：生物数据\n\n护甲等级"
    assert parsed.detail == {"page_count": 2, "headings_synthesized": 1,
                             "pdf_page_spans": [[1, 0, len(parsed.text)]]}


def test_pdf_heading_chunk_anchor_and_search_projection(module_db):
    text, count = parsers.synthesize_pdf_headings(
        "附录 B：生物数据\n" + "护甲等级生命值。" * 70
    )
    chunks = chunk_text(text, title_path="合成模组")
    assert count == 1 and chunks
    assert all(chunk.title_path == "合成模组 > 附录 B：生物数据" for chunk in chunks)
    assert all(chunk.content.startswith("附录 B：生物数据\n") for chunk in chunks)
    _register(module_db, _document("heading", text=text, title="合成模组"))
    hits = retrieval.search("附录B 生物数据", db_kind=DB_KIND_MODULE_KB, profile=module_db)
    assert hits and all(hit.title_path == "合成模组 > 附录 B：生物数据" for hit in hits)
    context = retrieval.build_context(hits, db_kind=DB_KIND_MODULE_KB, profile=module_db)
    assert "合成模组" in context
    # build_context 来源投影仍取 documents.title_path，不受 R2-b 单点改动影响。
    assert _ids(module_db, store.DOCS_TABLE, "title_path") == {"合成模组"}


def test_corpus_version_salt_determinism_and_v1_id(module_db, tmp_path):
    source = tmp_path / "salt.txt"
    source.write_text("合成模组内容", encoding="utf-8")
    first = pipeline.build_plan([str(source)], "salt", module_db)
    second = pipeline.build_plan([str(source)], "salt", module_db)
    assert first.corpus_version == second.corpus_version
    assert first.corpus_version.endswith(".p3") and pipeline.PARSER_VERSION == 3
    historical = first.corpus_version.removesuffix(".p3") + ".p2"
    assert pipeline.doc_id_for(historical, source.name) != pipeline.doc_id_for(first.corpus_version, source.name)


@pytest.mark.parametrize("target_index", [0, 1])
def test_purge_four_tables_search_and_reinsert_alignment(module_db, target_index):
    documents = [_document("old"), _document("other", source="other.txt")]
    _register(module_db, *documents)
    with db_connect(DB_KIND_MODULE_KB, profile=module_db) as conn:
        old_ids = {row[0] for row in conn.execute(
            f"SELECT id FROM {store.CHUNKS_TABLE} WHERE doc_id = ?", (documents[target_index].doc_id,)
        )}
    assert store.purge_documents([documents[target_index].doc_id, "absent"],
                                db_kind=DB_KIND_MODULE_KB, profile=module_db) == 1
    remaining = _ids(module_db, store.CHUNKS_TABLE, "id")
    assert old_ids.isdisjoint(remaining)
    assert _ids(module_db, store.VEC_TABLE) == _ids(module_db, store.FTS_TABLE) == remaining
    with db_connect(DB_KIND_MODULE_KB, profile=module_db) as conn:
        assert {row.rowid for row in fts_search(conn, store.FTS_TABLE, "护甲等级", 100)} == remaining
        assert {row.rowid for row in knn_query(conn, store.VEC_TABLE, [0.0] * EMBEDDING_DIM, 100)} == remaining
    _register(module_db, _document("new"))
    assert _ids(module_db, store.CHUNKS_TABLE, "id") == _ids(module_db, store.VEC_TABLE) == _ids(module_db, store.FTS_TABLE)


def test_purge_all_and_empty_noop(module_db, monkeypatch):
    _register(module_db, _document("only"))
    assert store.purge_documents(["only", "only"], db_kind=DB_KIND_MODULE_KB, profile=module_db) == 1
    assert not _ids(module_db, store.DOCS_TABLE, "doc_id")
    for table in (store.CHUNKS_TABLE, store.VEC_TABLE, store.FTS_TABLE):
        assert not _ids(module_db, table)
    _register(module_db, _document("after-empty"))
    assert _ids(module_db, store.CHUNKS_TABLE, "id") == _ids(module_db, store.VEC_TABLE) == _ids(module_db, store.FTS_TABLE)
    def forbidden(*args, **kwargs):
        raise AssertionError("empty purge must not connect")
    monkeypatch.setattr(store, "db_connect", forbidden)
    assert store.purge_documents([], db_kind=DB_KIND_MODULE_KB, profile=module_db) == 0


def test_purge_failure_rolls_back_all_documents(module_db, monkeypatch):
    _register(module_db, _document("one"), _document("two"))
    before = {table: _ids(module_db, table) for table in
              (store.DOCS_TABLE, store.CHUNKS_TABLE, store.VEC_TABLE, store.FTS_TABLE)}
    original = store.db_connect

    @contextmanager
    def failing_connection(*args, **kwargs):
        with original(*args, **kwargs) as conn:
            class Proxy:
                def execute(self, sql, params=()):
                    if sql.startswith(f"DELETE FROM {store.FTS_TABLE}") and len(params) and params[0] == 2:
                        raise sqlite3.OperationalError("synthetic failure after vector delete")
                    return conn.execute(sql, params)
            yield Proxy()

    monkeypatch.setattr(store, "db_connect", failing_connection)
    with pytest.raises(sqlite3.Error):
        store.purge_documents(["one", "two"], db_kind=DB_KIND_MODULE_KB, profile=module_db)
    assert {table: _ids(module_db, table) for table in before} == before


def _migration_plan(profile, tmp_path):
    source = tmp_path / "alice.txt"
    source.write_text("护甲等级 生物数据", encoding="utf-8")
    plan = pipeline.build_plan([str(source)], "migration", profile)
    item = plan.candidates[0]
    old_id = pipeline.doc_id_for(plan.corpus_version.removesuffix(".p3") + ".p2", item.rel_path)
    _register(profile, _document(old_id, source=item.rel_path, module=plan.module_id),
              _document("different-source", source="bob.txt", module=plan.module_id),
              _document("different-module", source=item.rel_path, module="mod-other"))
    return plan, item, old_id


def test_pipeline_migrates_only_same_module_source(module_db, tmp_path):
    plan, item, old_id = _migration_plan(module_db, tmp_path)
    outcome = pipeline.ingest_one(item, plan)
    assert outcome.category == pipeline.CAT_INGESTED and outcome.detail is None
    assert _ids(module_db, store.DOCS_TABLE, "doc_id") == {
        outcome.doc_id, "different-source", "different-module"
    }
    with db_connect(DB_KIND_MODULE_KB, profile=module_db) as conn:
        assert not conn.execute(f"SELECT 1 FROM {store.CHUNKS_TABLE} WHERE doc_id=?", (old_id,)).fetchone()
        meta = json.loads(conn.execute(f"SELECT meta FROM {store.DOCS_TABLE} WHERE doc_id=?", (outcome.doc_id,)).fetchone()[0])
    assert meta["corpus_version"] == plan.corpus_version


def test_pipeline_skipped_has_zero_purge(module_db, tmp_path, monkeypatch):
    plan, item, _ = _migration_plan(module_db, tmp_path)
    first = pipeline.ingest_one(item, plan)
    def forbidden(*args, **kwargs):
        raise AssertionError("idempotent reingest must not purge")
    monkeypatch.setattr(pipeline, "purge_documents", forbidden)
    repeated = pipeline.ingest_one(item, plan)
    assert repeated.category == pipeline.CAT_SKIPPED and repeated.doc_id == first.doc_id


def test_module_index_reuses_only_compatible_file_and_vector_inputs(module_db, tmp_path, monkeypatch):
    from app.core import prepare_source

    original = tmp_path / "主卷.txt"
    original.write_text("海港守卫，在午夜合上木门。", encoding="utf-8")
    extra = tmp_path / "补遗.txt"
    extra.write_text("守卫收到来自商会的信。", encoding="utf-8")
    original_parse = pipeline.parse_file
    parsed = []
    embedded = []

    def observe_parse(path, fmt):
        parsed.append(path.name)
        return original_parse(path, fmt)

    def observe_embed(texts):
        embedded.extend(texts)
        return [[0.25] * EMBEDDING_DIM for _ in texts]

    monkeypatch.setattr(pipeline, "parse_file", observe_parse)
    monkeypatch.setattr(store, "embed_documents", observe_embed)

    def ingest(module, *sources):
        plan = pipeline.build_plan([str(path) for path in sources], module, module_db)
        return {item.rel_path: pipeline.ingest_one(item, plan) for item in plan.candidates}

    first = ingest("港城", original)[original.name]
    module_id = pipeline.module_id_for(module_db, "港城")
    revision = prepare_source.read_snapshot(module_db, module_id).revision
    original_chunks = _ids(module_db, store.CHUNKS_TABLE, "id")
    assert first.category == pipeline.CAT_INGESTED and len(embedded) == 1
    parsed.clear()
    embedded.clear()

    appended = ingest("港城", original, extra)
    assert appended[original.name].doc_id == first.doc_id and appended[original.name].category == pipeline.CAT_SKIPPED
    assert parsed == [extra.name] and len(embedded) == 1
    assert original_chunks < _ids(module_db, store.CHUNKS_TABLE, "id")
    assert prepare_source.read_snapshot(module_db, module_id).revision != revision
    parsed.clear()
    embedded.clear()

    other = ingest("另一场景", original)[original.name]
    assert other.doc_id != first.doc_id and not parsed and not embedded
    renamed = tmp_path / "改名.txt"
    renamed.write_bytes(original.read_bytes())
    ingest("另一场景", renamed)
    assert not parsed and len(embedded) == 1 and embedded[0].startswith("改名\n")

    monkeypatch.setattr(store.embedding, "DOCUMENT_EMBEDDING_REVISION", "test-revision-2")
    embedded.clear()
    migrated = ingest("另一场景", original)[original.name]
    assert migrated.doc_id != other.doc_id and not parsed and len(embedded) == 1
    assert other.doc_id not in _ids(module_db, store.DOCS_TABLE, "doc_id")


def test_pipeline_purge_failure_keeps_success_and_old_data(module_db, tmp_path, monkeypatch, caplog):
    plan, item, old_id = _migration_plan(module_db, tmp_path)
    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("synthetic purge failure")
    monkeypatch.setattr(pipeline, "purge_documents", fail)
    outcome = pipeline.ingest_one(item, plan)
    assert outcome.category == pipeline.CAT_INGESTED and outcome.detail == "stale_purge_failed"
    assert {old_id, outcome.doc_id}.issubset(_ids(module_db, store.DOCS_TABLE, "doc_id"))
    assert "旧版本清理失败" in caplog.text


def test_existing_single_file_id_survives_append_and_archive_resume(module_db, tmp_path, monkeypatch):
    source = tmp_path / "main.txt"
    source.write_text("港口守卫每天记录进港船只。", encoding="utf-8")
    supplemental = tmp_path / "extra.txt"
    supplemental.write_text("海风渐起。", encoding="utf-8")
    legacy_plan = pipeline.build_plan([str(source)], "历史模组", module_db)
    legacy_id = pipeline.doc_id_for(legacy_plan.corpus_version, source.name)
    _register(module_db, _document(legacy_id, source=source.name, module=legacy_plan.module_id))
    actual_parse = pipeline.parse_file

    def parse_only_supplemental(path, fmt):
        assert path == supplemental
        return actual_parse(path, fmt)

    monkeypatch.setattr(pipeline, "parse_file", parse_only_supplemental)
    plan = pipeline.build_plan([str(source), str(supplemental)], "历史模组", module_db)
    outcomes = {item.rel_path: pipeline.ingest_one(item, plan) for item in plan.candidates}
    assert outcomes[source.name].doc_id == legacy_id
    assert outcomes[source.name].category == pipeline.CAT_SKIPPED
    assert outcomes[source.name].archive == pipeline.ARCHIVE_COPIED
    assert outcomes[supplemental.name].category == pipeline.CAT_INGESTED

    monkeypatch.setattr(store.embedding, "DOCUMENT_EMBEDDING_REVISION", "test-revision-2")
    monkeypatch.setattr(pipeline, "parse_file", actual_parse)
    upgraded = pipeline.ingest_one(legacy_plan.candidates[0], legacy_plan)
    assert upgraded.doc_id != legacy_id and upgraded.category == pipeline.CAT_INGESTED
    assert legacy_id not in _ids(module_db, store.DOCS_TABLE, "doc_id")


@pytest.mark.parametrize("query", [
    "怪物面板", "怪物数据", "生物数据", "数据面板", "属性面板", "完整面板", "面板",
    "Stat Block", "STATBLOCK",
])
def test_meta_terms_all_triggers(query):
    result = knowledge.expand_meta_terms(query)
    expected = knowledge.META_TERM_EXPANSIONS[1 if "stat" in query.casefold() else 0][1]
    assert result == expected


def test_meta_terms_none_and_merge_order():
    assert knowledge.expand_meta_terms("火球术的规则是什么") is None
    assert knowledge.expand_meta_terms("") is None
    assert knowledge.expand_meta_terms("怪物面板 STAT BLOCK") == knowledge.META_TERM_EXPANSIONS[0][1]


def test_fts_expansion_recalls_without_literal_overlap(module_db, monkeypatch):
    _register(module_db, _document("armor", text="护甲等级", title=None))
    monkeypatch.setattr(retrieval, "knn_query", lambda *args: ())
    plain = retrieval.search("怪物面板", db_kind=DB_KIND_MODULE_KB, profile=module_db)
    expanded = retrieval.search("怪物面板", db_kind=DB_KIND_MODULE_KB, profile=module_db,
                                fts_expansion="护甲等级")
    assert plain == []
    assert len(expanded) == 1 and expanded[0].doc_id == "armor"
    assert expanded[0].channels == frozenset({retrieval.CHANNEL_FTS})


def test_search_none_empty_expansion_and_three_lists(module_db, monkeypatch):
    _register(module_db, _document("armor", text="护甲等级", title=None))
    calls = []
    monkeypatch.setattr(retrieval, "embed_query",
                        lambda query: calls.append(query) or [0.0] * EMBEDDING_DIM)
    kwargs = {"db_kind": DB_KIND_MODULE_KB, "profile": module_db}
    baseline = retrieval.search("护甲等级", **kwargs)
    assert baseline == retrieval.search("护甲等级", fts_expansion=None, **kwargs)
    assert baseline == retrieval.search("护甲等级", fts_expansion="   ", **kwargs)
    fused = retrieval.search("护甲等级", fts_expansion="护甲等级", **kwargs)
    assert baseline[0].score == 2.0 / (retrieval.RRF_K + 1)
    assert fused[0].score == 3.0 / (retrieval.RRF_K + 1)
    assert fused[0].channels == frozenset({"fts", "vec"})
    assert calls == ["护甲等级"] * 4


def _hit(chunk_id, title="玩家手册2024 > 战斗", channels=frozenset({"fts"})):
    return retrieval.SearchHit(chunk_id, str(chunk_id), 0, "合成内容", title, 99.0, channels)


def test_merge_default_compatible_and_weighted_reorder():
    groups = [[_hit(1)], [_hit(2), _hit(3)]]
    baseline = retrieval.merge_ranked(groups, top_k=3)
    assert baseline == retrieval.merge_ranked(groups, top_k=3, weight_for=None)
    assert baseline == retrieval.merge_ranked(groups, top_k=3, weight_for=lambda group, hit: 1.0)
    weighted = retrieval.merge_ranked(groups, top_k=3,
                                      weight_for=lambda group, hit: 0.95 if group == 0 else 1.0)
    assert [(row.group_index, row.hit.chunk_id) for row in weighted] == [(1, 2), (1, 3), (0, 1)]
    assert weighted[1].score == 1.0 / (retrieval.RRF_K + 2)
    assert retrieval.merge_ranked(groups, top_k=1, weight_for=lambda group, hit: 0.95 if group == 0 else 1.0) == weighted[:1]


@pytest.mark.parametrize("weight", [0.0, -1.0, float("nan"), float("inf"), -float("inf")])
def test_merge_invalid_weight(weight):
    with pytest.raises(ValueError):
        retrieval.merge_ranked([[_hit(1)]], top_k=1, weight_for=lambda group, hit: weight)


def test_tier_all_inventory_prefixes():
    # §2.4 全部书目前缀及前置件逐项锁定，未知书目保持官方拓展默认档。
    expected = {
        "第三方": 0.70, "模组": 0.70, "怪物图鉴2025": 0.95, "怪物图鉴": 0.90,
        "多元宇宙的怪物": 0.85, "城主指南2024": 0.95, "瓦罗怪物指南": 0.85,
        "荒洲探险家指南": 0.85, "其他": 0.70, "珊娜萨的万事指南": 0.85,
        "玩家手册2024": 0.95, "被遗忘的国度": 0.85, "万象无常书": 0.85,
        "艾伯伦：从终末战争中崛起": 0.85, "城主指南": 0.90, "魔邓肯的众敌卷册": 0.85,
        "巨人之荣耀": 0.85, "玩家手册": 0.90, "范·里希腾的鸦阁魔域指南": 0.85,
        "塞洛斯之神话奥德赛": 0.85, "塔莎的万事坩埚": 0.85, "艾伯伦：奇械锻炉": 0.85,
        "拉尼卡公会长指南": 0.85, "费资本的巨龙宝库": 0.85, "鸦阁魔域：魔障深藏": 0.85,
        "DNDBeyond": 0.70, "艾奎兹玄有限责任公司": 0.85, "斯翠海文：混沌研习": 0.85,
        "龙枪：龙后之影": 0.85, "莫提的位面游记": 0.85, "剑湾冒险者指南": 0.85,
        "印记城与外域": 0.85, "星界冒险者指南": 0.85, "布布的星界怪兽展": 0.85,
        "贤者谏言2025": 0.85, "艾伯伦寻路者指南": 0.85, "空白页模板": 0.70, "速查": 0.85,
        "鸣谢列表": 0.85, "更新日志": 0.85, "旧版说明": 0.85, "启封奥秘": 0.85,
        "分隔符": 0.85, "写在前面": 0.85, "template": 0.70, "template2": 0.70,
    }
    assert len(expected) >= 40
    for book, weight in expected.items():
        for title in (book, book + " > 合成小节"):
            assert knowledge.tier_weight_for(scope="global", title_path=title, is_alias=False) == weight


def test_tier_alias_module_and_unknown():
    for title in (None, "未知书目", "第三方 > 生物"):
        assert knowledge.tier_weight_for(scope="module", title_path=title, is_alias=False) == 1.0
        assert knowledge.tier_weight_for(scope="global", title_path=title, is_alias=True) == 1.0
    assert knowledge.tier_weight_for(scope="global", title_path=None, is_alias=False) == 0.85
    assert knowledge.tier_weight_for(scope="global", title_path="未知书目", is_alias=False) == 0.85


def test_console_expands_two_libraries_keeps_alias_and_tiers(module_db, monkeypatch):
    calls = []
    alias = _hit(1, "第三方 > 锚点", frozenset({"alias"}))
    global_hit = _hit(2, "玩家手册2024 > 生物")
    module_hit = _hit(3, "合成模组 > 附录 B")
    # 使模组库存在，跨库编排仍使用真实 merge_ranked。
    _register(module_db, _document("exists"))
    monkeypatch.setattr(knowledge, "alias_channel_hits_for_query",
                        lambda query: calls.append(("alias", query, None)) or [alias])
    monkeypatch.setattr(knowledge, "_search_global",
                        lambda query, **kwargs: calls.append(("global", query, kwargs)) or [alias, global_hit])
    monkeypatch.setattr(knowledge, "_search_module",
                        lambda query, **kwargs: calls.append(("module", query, kwargs)) or [module_hit])
    result = knowledge.search_console_knowledge("怪物面板", profile=module_db)
    assert [hit.chunk_id for hit in result.hits] == [1, 3, 2]
    assert calls[0] == ("alias", "怪物面板", None)
    assert calls[1][2]["fts_expansion"] == calls[2][2]["fts_expansion"] == knowledge.expand_meta_terms("怪物面板")
    assert all(set(ref) == {"docId", "titlePath", "score", "scope"} for ref in result.references())
    assert result.hits[-1].score == 0.95 / (retrieval.RRF_K + 1)


def test_debug_scope_has_no_expansion_or_tier(monkeypatch):
    calls = []
    hit = _hit(1, "第三方 > 生物")
    monkeypatch.setattr(knowledge, "_search_global",
                        lambda query, **kwargs: calls.append(kwargs) or [hit])
    result = knowledge.search_scope_result("怪物面板", scope="global")
    assert calls == [{"top_k": knowledge.DEFAULT_TOP_K}]
    assert result.hits[0].score == hit.score
