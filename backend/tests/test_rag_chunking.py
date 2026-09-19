"""
切块定案测试（D3-R1）：400 上限 / overlap / 语义边界优先 / 小词条不拆 /
title_path 传递 / 超长段硬切。
"""

from __future__ import annotations

import pytest

from app.core.rag.chunking import (
    BIG_DOC_THRESHOLD,
    chunk_text,
    is_big_aggregate,
)


def test_small_entry_not_split() -> None:
    text = "火球术：三环塑能系法术，射程 150 尺。"
    chunks = chunk_text(text, title_path="玩家手册 > 法术 > 火球术")
    assert len(chunks) == 1
    assert chunks[0].content == text
    assert chunks[0].ordinal == 0


def test_title_path_propagated() -> None:
    chunks = chunk_text("任意短文本", title_path="书 > 章 > 词条")
    assert chunks[0].title_path == "书 > 章 > 词条"
    assert chunks[0].meta["heading_path"] == "书 > 章 > 词条"
    assert chunks[0].meta["chunk_index"] == 0


def test_heading_boundary_priority() -> None:
    text = "# 第一章\n" + "甲。" * 100 + "\n# 第二章\n" + "乙。" * 100
    chunks = chunk_text(text, title_path="书")
    assert len(chunks) == 2
    assert chunks[0].content.startswith("第一章")
    assert chunks[1].content.startswith("第二章")
    # 文内标题追加为子路径
    assert chunks[1].title_path == "书 > 第二章"


def test_heading_without_title_path() -> None:
    # 超过 400 字才会进入分节切块路径（小词条不拆、保持调用方给的 title_path）
    text = "# 词条名\n" + "正文。" * 200
    chunks = chunk_text(text)
    assert chunks[0].title_path == "词条名"


def test_paragraph_greedy_pack_and_size_cap() -> None:
    paragraphs = "\n\n".join(["段" + "子" * 180] * 5)
    chunks = chunk_text(paragraphs)
    assert len(chunks) == 3  # 每块至多 2 段（364 字），第三段另起
    assert all(len(chunk.content) <= 400 for chunk in chunks)


def test_long_paragraph_hard_cut_with_overlap() -> None:
    big_paragraph = "".join(f"第{i}句" + "字" * 30 + "。" for i in range(40))
    chunks = chunk_text(big_paragraph)
    assert len(chunks) >= 3
    assert all(len(chunk.content) <= 400 for chunk in chunks)
    # overlap=40 生效：后块以前块末尾 40 字开头
    tail = chunks[0].content[-40:]
    assert chunks[1].content.startswith(tail)


def test_overlap_custom_value() -> None:
    big_paragraph = "".join(f"句{i}" + "字" * 40 + "。" for i in range(30))
    chunks = chunk_text(big_paragraph, overlap=20)
    assert len(chunks) >= 2
    assert chunks[1].content.startswith(chunks[0].content[-20:])
    assert not chunks[1].content.startswith(chunks[0].content[-21:])


def test_unpunctuated_text_char_hard_cut() -> None:
    chunks = chunk_text("字" * 1000)
    assert len(chunks) >= 3
    assert all(len(chunk.content) <= 400 for chunk in chunks)
    # 内容无丢失（overlap 之外的总字数守恒）
    total = sum(len(chunk.content) for chunk in chunks)
    assert total >= 1000


def test_semantic_cut_has_no_overlap() -> None:
    paragraphs = "\n\n".join(["段" + "子" * 180] * 4)
    chunks = chunk_text(paragraphs)
    # 段落边界切块不带 overlap：第二块不会以第一块结尾开头
    assert not chunks[1].content.startswith(chunks[0].content[-40:])


def test_blank_text_returns_empty() -> None:
    assert chunk_text("") == []
    assert chunk_text("   \n\n ") == []


def test_parameter_validation() -> None:
    with pytest.raises(ValueError, match="chunk_size"):
        chunk_text("文本", chunk_size=0)
    with pytest.raises(ValueError, match="overlap"):
        chunk_text("文本", overlap=400)


def test_is_big_aggregate_threshold() -> None:
    assert is_big_aggregate(BIG_DOC_THRESHOLD + 1)
    assert not is_big_aggregate(BIG_DOC_THRESHOLD)
    assert BIG_DOC_THRESHOLD == 4000


def test_ordinal_sequential() -> None:
    text = "# 一\n" + "甲。" * 150 + "\n# 二\n" + "乙。" * 150
    chunks = chunk_text(text)
    assert [chunk.ordinal for chunk in chunks] == list(range(len(chunks)))
