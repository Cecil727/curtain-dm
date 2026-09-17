"""sqlite-vec ``vec0`` 虚表最小访问面（架构文档 §4.3，排期 D2-R4）。

本模块只提供「建表 / 插入 / KNN」三件事，⛔ 不包含 embedding 推理，也⛔ 不提供跨库
ATTACH / JOIN。D3 的 fastembed 管线负责生成向量，再把 float32 序列交给本层。
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import sqlite_vec

#: vec0 虚表中的向量列名（D3 建表与查询共用）。
VECTOR_COLUMN: Final[str] = "embedding"

_TABLE_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_MAX_DIMENSION: Final[int] = 65_536


@dataclass(frozen=True, slots=True)
class VectorMatch:
    """一条 KNN 命中（``distance`` 越小越近）。"""

    rowid: int
    distance: float


def _validate_table_name(table_name: str) -> str:
    """校验虚表名，确保可安全拼入 vec0 DDL / 查询 SQL。"""
    if not isinstance(table_name, str) or _TABLE_NAME_RE.fullmatch(table_name) is None:
        raise ValueError("向量表名必须是 1~64 位字母 / 数字 / 下划线，且以字母或下划线开头")
    return table_name


def _validate_dimension(dim: int) -> int:
    """校验向量维度。"""
    if isinstance(dim, bool) or not isinstance(dim, int) or not 1 <= dim <= _MAX_DIMENSION:
        raise ValueError(f"向量维度必须是 1~{_MAX_DIMENSION} 的整数")
    return dim


def ensure_vector_table(conn: sqlite3.Connection, table_name: str, dim: int) -> None:
    """按需创建 ``vec0`` 虚表（重复调用幂等）。

    Args:
        conn: 已加载 sqlite-vec 扩展的连接。
        table_name: 虚表名（严格标识符校验）。
        dim: 向量维度；D3 的 bge-small-zh 口径为 512。
    """
    safe_name = _validate_table_name(table_name)
    safe_dim = _validate_dimension(dim)
    conn.execute(
        f"CREATE VIRTUAL TABLE IF NOT EXISTS {safe_name} "
        f"USING vec0({VECTOR_COLUMN} float[{safe_dim}])"
    )


def insert_vectors(
    conn: sqlite3.Connection,
    table_name: str,
    vectors: Sequence[Sequence[float]],
) -> list[int]:
    """插入若干 float32 向量，返回对应的 SQLite rowid 列表。

    空序列是合法 no-op，返回空列表；向量由 ``sqlite-vec`` 官方 helper 序列化为
    little-endian float32 原始字节。
    """
    safe_name = _validate_table_name(table_name)
    rowids: list[int] = []
    for vector in vectors:
        cursor = conn.execute(
            f"INSERT INTO {safe_name}({VECTOR_COLUMN}) VALUES (?)",
            (sqlite_vec.serialize_float32(list(vector)),),
        )
        rowids.append(int(cursor.lastrowid))
    return rowids


def knn_query(
    conn: sqlite3.Connection,
    table_name: str,
    vector: Sequence[float],
    k: int,
) -> tuple[VectorMatch, ...]:
    """执行 KNN 查询，按距离升序返回最多 ``k`` 条命中。"""
    safe_name = _validate_table_name(table_name)
    if isinstance(k, bool) or not isinstance(k, int) or k <= 0:
        raise ValueError("k 必须是正整数")
    rows = conn.execute(
        f"""
        SELECT rowid, distance
        FROM {safe_name}
        WHERE {VECTOR_COLUMN} MATCH ?
        ORDER BY distance
        LIMIT ?
        """,
        (sqlite_vec.serialize_float32(list(vector)), k),
    ).fetchall()
    return tuple(VectorMatch(rowid=int(row[0]), distance=float(row[1])) for row in rows)


__all__ = [
    "VECTOR_COLUMN",
    "VectorMatch",
    "ensure_vector_table",
    "insert_vectors",
    "knn_query",
]
