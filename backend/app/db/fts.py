"""
FTS5 关键词检索最小公共面 + jieba 中文预分词（RAG 技术方案 §2/§6.1，排期 D3-R1）。

本模块与 :mod:`app.db.vectors` 同层同风格：只提供「建表 / 写入 / 检索」三件事，
⛔ 不含切块、embedding、HTTP 等业务语义。

表形态（申报）
------------
采用**独立 FTS5 表**（非 external-content）：FTS 列存的是 jieba 预分词后以空格连接
的文本，与 ``chunks.content`` 原文**内容不同**，external-content 的「内容镜像」语义
在此不成立。同步责任由调用方（core/rag 入库原语）承担：chunks / vec_index /
fts_index 三表在**同一事务**内写入，本层不提供触发器。

分词口径（申报）
--------------
jieba 分词封装放在 db 层（:func:`tokenize_for_fts`），入库与查询共用同一函数，
保证两侧口径**单点一致**；分词是纯文本处理，无业务语义，符合 db 层定位。
分词模式统一为 ``cut_for_search``（搜索引擎模式，细粒度保召回）。

查询语义（申报）
--------------
查询侧各分词以 ``OR`` 连接（BM25 负责精排）：中文口语查询含大量虚词，``AND``
连接会把「什么/会/的」等词卡成零命中；召回由 OR 保证，排序质量交给 BM25 与
向量通道并集（core/rag 检索层合并去重）。
"""

from __future__ import annotations

import logging
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import jieba

# jieba 首次分词会构建前缀词典并向 stderr 打 INFO 日志，压到 WARNING 保持输出干净。
jieba.setLogLevel(logging.WARNING)

_TABLE_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")

#: 分词结果中视为有效词的字符（汉字 / 字母 / 数字 / 下划线）
_WORD_CHAR_RE: Final[re.Pattern[str]] = re.compile(r"[\w一-鿿]")

#: FTS5 查询串中需要剥离的引号字符
_QUOTE_RE: Final[re.Pattern[str]] = re.compile(r'"')


@dataclass(frozen=True, slots=True)
class FtsMatch:
    """一条 FTS5 命中（``score`` 为 BM25 原值，**越小越相关**）。"""

    rowid: int
    score: float


def _validate_table_name(table_name: str) -> str:
    """校验虚表名，确保可安全拼入 FTS5 DDL / 查询 SQL（与 vectors.py 同规则）。"""
    if not isinstance(table_name, str) or _TABLE_NAME_RE.fullmatch(table_name) is None:
        raise ValueError("FTS 表名必须是 1~64 位字母 / 数字 / 下划线，且以字母或下划线开头")
    return table_name


def tokenize_for_fts(text: str) -> str:
    """中文预分词：jieba ``cut_for_search`` + 空格连接（FTS5 ``unicode61`` 可直接索引）。

    入库与查询**必须**都经本函数，保证两侧分词口径一致（RAG 技术方案 §6.1）。
    纯标点 / 空白分词被丢弃。
    """
    if not isinstance(text, str) or not text.strip():
        return ""
    tokens = [
        token.strip()
        for token in jieba.cut_for_search(text)
        if _WORD_CHAR_RE.search(token)
    ]
    return " ".join(tokens)


def ensure_fts_table(conn: sqlite3.Connection, table_name: str) -> None:
    """按需创建 FTS5 虚表（重复调用幂等）。

    单列 ``content``，存 jieba 预分词文本；分词器显式 ``unicode61``（空格分隔的
    预分词文本对默认分词器即可逐词索引）。
    """
    safe_name = _validate_table_name(table_name)
    conn.execute(
        f"CREATE VIRTUAL TABLE IF NOT EXISTS {safe_name} "
        f"USING fts5(content, tokenize='unicode61')"
    )


def insert_fts(
    conn: sqlite3.Connection,
    table_name: str,
    entries: Sequence[tuple[int, str]],
) -> None:
    """写入若干 FTS 记录：``(rowid, 原始文本)``，文本在本层统一分词后入库。

    ``rowid`` 必须与 ``chunks.id`` 对齐（由调用方保证），供检索结果回联原文。
    空序列是合法 no-op。
    """
    safe_name = _validate_table_name(table_name)
    for rowid, raw_text in entries:
        if isinstance(rowid, bool) or not isinstance(rowid, int) or rowid <= 0:
            raise ValueError("FTS 记录的 rowid 必须是正整数")
        conn.execute(
            f"INSERT INTO {safe_name}(rowid, content) VALUES (?, ?)",
            (rowid, tokenize_for_fts(raw_text)),
        )


def fts_search(
    conn: sqlite3.Connection,
    table_name: str,
    query: str,
    limit: int,
) -> tuple[FtsMatch, ...]:
    """BM25 关键词检索：查询经同一分词函数处理后以 ``OR`` 连接，按 BM25 升序返回。

    返回最多 ``limit`` 条；查询分词后无有效词时返回空元组。
    """
    safe_name = _validate_table_name(table_name)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("limit 必须是正整数")
    tokenized = tokenize_for_fts(query)
    if not tokenized:
        return ()
    # 逐词加双引号（防 FTS5 特殊字符），OR 连接保召回（见模块 docstring 申报）
    match_query = " OR ".join(
        f'"{_QUOTE_RE.sub(" ", token)}"' for token in tokenized.split(" ")
    )
    rows = conn.execute(
        f"""
        SELECT rowid, bm25({safe_name}) AS rank
        FROM {safe_name}
        WHERE {safe_name} MATCH ?
        ORDER BY rank
        LIMIT ?
        """,
        (match_query, limit),
    ).fetchall()
    return tuple(FtsMatch(rowid=int(row[0]), score=float(row[1])) for row in rows)


__all__ = [
    "FtsMatch",
    "ensure_fts_table",
    "fts_search",
    "insert_fts",
    "tokenize_for_fts",
]
