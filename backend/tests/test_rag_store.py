"""
入库原语测试（D3-R1）：三表联动 / rowid 对齐 / doc_id 幂等跳过 / 空壳拒绝。
"""

from __future__ import annotations

import json

import pytest

from app.core.rag.embedding import EMBEDDING_DIM, embed_query
from app.core.rag.store import (
    CHUNKS_TABLE,
    DOCS_TABLE,
    FTS_TABLE,
    VEC_TABLE,
    DocumentInput,
    register_documents,
)
from app.db import DB_KIND_GLOBAL_CORPUS, db_connect, knn_query

pytestmark = pytest.mark.usefixtures("embedding_model")


def _doc(doc_id: str, text: str, title_path: str | None = None) -> DocumentInput:
    return DocumentInput(doc_id=doc_id, text=text, title_path=title_path)


def test_three_tables_linked(data_dir) -> None:  # noqa: ARG001
    docs = [
        _doc("spell-fireball", "火球术：三环塑能系法术，射程150尺，20尺半径球状爆炸。",
             "玩家手册 > 法术详述 > 火球术"),
        _doc("spell-invisibility", "隐形术：二环幻术系法术，施法者或触碰的生物隐形。",
             "玩家手册 > 法术详述 > 隐形术"),
    ]
    results = register_documents(docs, db_kind=DB_KIND_GLOBAL_CORPUS)
    assert [(r.doc_id, r.skipped) for r in results] == [
        ("spell-fireball", False),
        ("spell-invisibility", False),
    ]
    assert all(r.chunk_count == 1 for r in results)
    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        assert conn.execute(f"SELECT COUNT(*) FROM {DOCS_TABLE}").fetchone()[0] == 2
        assert conn.execute(f"SELECT COUNT(*) FROM {CHUNKS_TABLE}").fetchone()[0] == 2
        assert conn.execute(f"SELECT COUNT(*) FROM {VEC_TABLE}").fetchone()[0] == 2
        assert conn.execute(f"SELECT COUNT(*) FROM {FTS_TABLE}").fetchone()[0] == 2
        row = conn.execute(
            f"SELECT doc_id, title_path, text_len FROM {DOCS_TABLE} WHERE doc_id = ?",
            ("spell-fireball",),
        ).fetchone()
        assert row["title_path"] == "玩家手册 > 法术详述 > 火球术"
        assert row["text_len"] > 0
        meta = conn.execute(
            f"SELECT meta FROM {CHUNKS_TABLE} WHERE doc_id = ?", ("spell-fireball",)
        ).fetchone()["meta"]
        assert json.loads(meta)["doc_id"] == "spell-fireball"


def test_rowid_alignment_knn_joins_chunk(data_dir) -> None:  # noqa: ARG001
    register_documents(
        [_doc("m-goblin", "哥布林：小型类人生物，群居，擅长伏击与偷袭。")],
        db_kind=DB_KIND_GLOBAL_CORPUS,
    )
    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        hits = knn_query(conn, VEC_TABLE, embed_query("哥布林"), 1)
        assert len(hits) == 1
        chunk = conn.execute(
            f"SELECT id, doc_id, content FROM {CHUNKS_TABLE} WHERE id = ?",
            (hits[0].rowid,),
        ).fetchone()
        assert chunk is not None
        assert chunk["doc_id"] == "m-goblin"


def test_doc_id_idempotent_skip(data_dir) -> None:  # noqa: ARG001
    doc = _doc("dup-doc", "同一份文档内容。")
    first = register_documents([doc], db_kind=DB_KIND_GLOBAL_CORPUS)
    second = register_documents([doc], db_kind=DB_KIND_GLOBAL_CORPUS)
    assert first[0].skipped is False
    assert second[0].skipped is True
    assert second[0].chunk_count == first[0].chunk_count
    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        assert conn.execute(f"SELECT COUNT(*) FROM {DOCS_TABLE}").fetchone()[0] == 1
        assert conn.execute(f"SELECT COUNT(*) FROM {CHUNKS_TABLE}").fetchone()[0] == 1


def test_empty_text_rejected(data_dir) -> None:  # noqa: ARG001
    with pytest.raises(ValueError, match="空壳"):
        register_documents([_doc("empty", "   ")], db_kind=DB_KIND_GLOBAL_CORPUS)
    with pytest.raises(ValueError, match="doc_id"):
        register_documents([_doc("  ", "正文")], db_kind=DB_KIND_GLOBAL_CORPUS)


def test_commit_batching(data_dir) -> None:  # noqa: ARG001
    docs = [_doc(f"batch-{i}", f"第{i}号测试文档，内容各不相同。") for i in range(12)]
    register_documents(docs, db_kind=DB_KIND_GLOBAL_CORPUS, commit_every=5)
    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        assert conn.execute(f"SELECT COUNT(*) FROM {DOCS_TABLE}").fetchone()[0] == 12


def test_embedding_dim_used_in_vec_table(data_dir) -> None:  # noqa: ARG001
    register_documents(
        [_doc("dim-check", "维度校验文档。")], db_kind=DB_KIND_GLOBAL_CORPUS
    )
    import sqlite3

    from app.db import insert_vectors

    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        # vec0 虚表按 EMBEDDING_DIM=512 建表；插入错维度应被 sqlite-vec 拒绝
        with pytest.raises(sqlite3.Error):
            insert_vectors(conn, VEC_TABLE, [[0.0] * (EMBEDDING_DIM - 1)])


def test_vec_rowid_mismatch_raises_and_leaves_nothing(data_dir, monkeypatch) -> None:  # noqa: ARG001
    """D1~D3 复盘 S8：rowid 对齐不变量可执行化——不一致当场 RuntimeError + 整库回滚。"""
    import app.core.rag.store as store_mod

    def _bad_insert_vectors(conn, table_name, vectors):  # noqa: ARG001
        return [999_999]

    original_insert_vectors = store_mod.insert_vectors
    monkeypatch.setattr(store_mod, "insert_vectors", _bad_insert_vectors)
    with pytest.raises(RuntimeError, match="rowid"):
        register_documents(
            [_doc("bad-rowid", "一些正文内容。")], db_kind=DB_KIND_GLOBAL_CORPUS
        )

    # 异常路径走 db_connect 回滚（含 DDL）：恢复正常插入后，库里只应有新文档。
    # ⛔ 不用 monkeypatch.undo()：它会把 data_dir fixture 的 setenv 一并撤销
    # （同一 monkeypatch 实例），后续写入将落到 backend/.userdata（全量跑实测踩坑）。
    monkeypatch.setattr(store_mod, "insert_vectors", original_insert_vectors)
    register_documents(
        [_doc("rollback-ok", "另一些正文内容。")], db_kind=DB_KIND_GLOBAL_CORPUS
    )
    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        rows = conn.execute(f"SELECT doc_id FROM {DOCS_TABLE}").fetchall()
        assert [row["doc_id"] for row in rows] == ["rollback-ok"]
