"""
混合检索与 small-to-big 组装测试（D3-R1），含 Day 3 双库隔离门预演。
"""

from __future__ import annotations

import pytest

from app.core import config as config_core
from app.core.rag.retrieval import build_context, search
from app.core.rag.store import DocumentInput, register_documents
from app.db import DB_KIND_GLOBAL_CORPUS, DB_KIND_MODULE_KB

pytestmark = pytest.mark.usefixtures("embedding_model")

PROFILE_A = "隔离档案甲"
PROFILE_B = "隔离档案乙"


def _doc(doc_id: str, text: str, title_path: str | None = None) -> DocumentInput:
    return DocumentInput(doc_id=doc_id, text=text, title_path=title_path)


def _big_doc_text(paragraphs: int = 12) -> str:
    """构造 >4000 字聚合页：每段 ~400 字带唯一标记；第 6 段内容独特（检索靶段）。"""
    parts = []
    for i in range(paragraphs):
        if i == 6:
            filler = "紫晶花生长在幽暗峡谷，月光下会发光，是配制隐身药剂的核心材料。" * 8
        else:
            filler = "这是聚合页正文内容。" * 40
        parts.append(f"标记{i:02d}节。" + filler)
    return "\n\n".join(parts)


def test_hybrid_merge_dedup_channels(data_dir) -> None:  # noqa: ARG001
    register_documents(
        [
            _doc("fireball", "火球术：三环塑能系法术，射程150尺，爆炸造成火焰伤害。",
                 "玩家手册 > 法术 > 火球术"),
            _doc("invisibility", "隐形术：二环幻术系法术，目标从视线中消失。",
                 "玩家手册 > 法术 > 隐形术"),
        ],
        db_kind=DB_KIND_GLOBAL_CORPUS,
    )
    hits = search("火球术的射程", db_kind=DB_KIND_GLOBAL_CORPUS, top_k=5)
    assert hits, "应有命中"
    top = hits[0]
    assert top.doc_id == "fireball"
    assert top.title_path == "玩家手册 > 法术 > 火球术"
    # 同一 chunk 双通道命中：合并去重为一条，channels 记录来源
    assert top.channels == frozenset({"fts", "vec"})
    assert sum(1 for hit in hits if hit.doc_id == "fireball") == 1
    assert all(hit.score > 0 for hit in hits)
    assert [hit.score for hit in hits] == sorted(
        (hit.score for hit in hits), reverse=True
    )


def test_search_empty_db_returns_empty(data_dir) -> None:  # noqa: ARG001
    """未建过索引的库 = 合法零命中。"""
    assert search("任意查询", db_kind=DB_KIND_GLOBAL_CORPUS) == []


def test_search_top_k_validation(data_dir) -> None:  # noqa: ARG001
    with pytest.raises(ValueError, match="top_k"):
        search("查询", db_kind=DB_KIND_GLOBAL_CORPUS, top_k=0)


def test_build_context_small_doc_full_page(data_dir) -> None:  # noqa: ARG001
    full_text = "火球术：三环塑能系法术。施法时间1动作，射程150尺。爆炸造成8d6火焰伤害。"
    register_documents(
        [_doc("small-doc", full_text, "玩家手册 > 法术 > 火球术")],
        db_kind=DB_KIND_GLOBAL_CORPUS,
    )
    hits = search("火球术", db_kind=DB_KIND_GLOBAL_CORPUS, top_k=3)
    context = build_context(hits, db_kind=DB_KIND_GLOBAL_CORPUS)
    assert context.startswith("[背景知识]")
    assert "（来源：玩家手册 > 法术 > 火球术）" in context
    assert full_text in context  # ≤4000 字回传整页


def test_build_context_big_doc_neighbor_chunks(data_dir) -> None:  # noqa: ARG001
    text = _big_doc_text()
    assert len(text) > 4000
    register_documents(
        [_doc("big-doc", text, "万法大全 > 聚合页")],
        db_kind=DB_KIND_GLOBAL_CORPUS,
    )
    hits = search("紫晶花 隐身药剂", db_kind=DB_KIND_GLOBAL_CORPUS, top_k=1)
    assert len(hits) == 1
    assert "紫晶花" in hits[0].content  # 单命中定位靶段
    context = build_context(hits, db_kind=DB_KIND_GLOBAL_CORPUS)
    assert "紫晶花" in context
    assert "标记00" not in context  # >4000 字只回传命中块 ± 邻块，非整页
    assert len(context) < len(text)


def test_build_context_empty_hits() -> None:
    assert build_context([], db_kind=DB_KIND_GLOBAL_CORPUS) == ""


def test_dual_db_isolation(data_dir) -> None:  # noqa: ARG001
    """Day 3 验收总闸预演：全局库 + 模组库物理隔离，检索各自命中、互不可见。"""
    config_core.create_profile(PROFILE_A)
    config_core.create_profile(PROFILE_B)
    register_documents(
        [_doc("global-rule", "全局规则：先攻检定决定战斗回合顺序。")],
        db_kind=DB_KIND_GLOBAL_CORPUS,
    )
    register_documents(
        [_doc("module-a-secret", "模组甲秘密：村长其实是变形怪。")],
        db_kind=DB_KIND_MODULE_KB, profile=PROFILE_A,
    )
    register_documents(
        [_doc("module-b-secret", "模组乙秘密：古井底沉着龙蛋。")],
        db_kind=DB_KIND_MODULE_KB, profile=PROFILE_B,
    )

    global_hits = search("先攻检定", db_kind=DB_KIND_GLOBAL_CORPUS)
    assert {hit.doc_id for hit in global_hits} == {"global-rule"}

    hits_a = search("村长", db_kind=DB_KIND_MODULE_KB, profile=PROFILE_A)
    assert {hit.doc_id for hit in hits_a} == {"module-a-secret"}

    hits_b = search("龙蛋", db_kind=DB_KIND_MODULE_KB, profile=PROFILE_B)
    assert {hit.doc_id for hit in hits_b} == {"module-b-secret"}

    # 互查零串台：B 库里搜 A 的秘密，任何命中都不得来自 A 的文档
    cross_b = search("村长 变形怪", db_kind=DB_KIND_MODULE_KB, profile=PROFILE_B)
    assert all(hit.doc_id != "module-a-secret" for hit in cross_b)
    cross_a = search("古井 龙蛋", db_kind=DB_KIND_MODULE_KB, profile=PROFILE_A)
    assert all(hit.doc_id != "module-b-secret" for hit in cross_a)
    cross_global = search("村长 变形怪", db_kind=DB_KIND_GLOBAL_CORPUS)
    assert all(hit.doc_id != "module-a-secret" for hit in cross_global)


def test_semantic_query_hits(data_dir) -> None:  # noqa: ARG001
    """近义 / 口语化查询语义命中（向量通道价值）。"""
    register_documents(
        [
            _doc("opportunity-attack",
                 "借机攻击：当敌方生物离开你的触及范围时，你可以用反应对其进行一次近战攻击。",
                 "玩家手册 > 战斗 > 借机攻击"),
            _doc("grapple", "擒抱：用至少一只空闲的手抓住目标，需进行力量（运动）检定对抗。",
                 "玩家手册 > 战斗 > 擒抱"),
        ],
        db_kind=DB_KIND_GLOBAL_CORPUS,
    )
    hits = search("离开敌人身边会触发什么攻击", db_kind=DB_KIND_GLOBAL_CORPUS, top_k=3)
    assert hits
    assert hits[0].doc_id == "opportunity-attack"
