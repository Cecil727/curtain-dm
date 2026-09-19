"""
db 层 FTS5 公共面测试（D3-R1）：jieba 分词 / 建表 / 写入 / BM25 检索。
"""

from __future__ import annotations

import sqlite3

import pytest

from app.db import (
    DB_KIND_GLOBAL_CORPUS,
    db_connect,
    ensure_fts_table,
    fts_search,
    insert_fts,
    tokenize_for_fts,
)


@pytest.fixture()
def conn(data_dir):  # noqa: ARG001 - data_dir 负责注入 CURTAIN_DATA_DIR
    with db_connect(DB_KIND_GLOBAL_CORPUS) as connection:
        ensure_fts_table(connection, "fts_index")
        yield connection


def test_tokenize_splits_chinese() -> None:
    tokenized = tokenize_for_fts("火球术的射程是150尺")
    assert "火球" in tokenized
    assert "射程" in tokenized
    assert " " in tokenized  # 空格连接


def test_tokenize_empty_and_punctuation() -> None:
    assert tokenize_for_fts("") == ""
    assert tokenize_for_fts("   ") == ""
    assert tokenize_for_fts("，。！？") == ""


def test_ensure_fts_table_idempotent(conn: sqlite3.Connection) -> None:
    ensure_fts_table(conn, "fts_index")  # 重复调用不炸
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE name = 'fts_index'"
    ).fetchone()
    assert row is not None


def test_insert_and_search_chinese(conn: sqlite3.Connection) -> None:
    insert_fts(conn, "fts_index", [(1, "火球术是三环塑能系法术，射程150尺")])
    insert_fts(conn, "fts_index", [(2, "隐形术让施法者从视线中消失")])

    hits = fts_search(conn, "fts_index", "火球术的射程", 5)
    assert len(hits) >= 1
    assert hits[0].rowid == 1
    assert all(hit.rowid != 2 or hit.score > hits[0].score for hit in hits)


def test_search_bm25_orders_by_relevance(conn: sqlite3.Connection) -> None:
    insert_fts(conn, "fts_index", [(1, "法术 法术 法术 火球")])
    insert_fts(conn, "fts_index", [(2, "无关内容完全没有交集")])
    hits = fts_search(conn, "fts_index", "火球", 5)
    assert [hit.rowid for hit in hits] == [1]
    assert hits[0].score < 0  # bm25 原值，越小越相关


def test_search_query_without_valid_tokens_returns_empty(conn: sqlite3.Connection) -> None:
    insert_fts(conn, "fts_index", [(1, "任何内容")])
    assert fts_search(conn, "fts_index", "！！！", 5) == ()


def test_search_limit_validation(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="limit"):
        fts_search(conn, "fts_index", "查询", 0)


def test_insert_rowid_validation(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="rowid"):
        insert_fts(conn, "fts_index", [(0, "非法 rowid")])


def test_table_name_validation(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="表名"):
        ensure_fts_table(conn, "bad;drop")


def test_insert_empty_entries_noop(conn: sqlite3.Connection) -> None:
    insert_fts(conn, "fts_index", [])
    assert fts_search(conn, "fts_index", "任意", 5) == ()
