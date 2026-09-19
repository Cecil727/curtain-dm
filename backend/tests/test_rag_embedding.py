"""
fastembed 向量化封装测试（D3-R1）：真模型（session 级单例）/ dim=512 /
查文不对称前缀生效。
"""

from __future__ import annotations

import pytest

from app.core.rag.embedding import EMBEDDING_DIM, embed_documents, embed_query

pytestmark = pytest.mark.usefixtures("embedding_model")


def test_embedding_dim_constant() -> None:
    assert EMBEDDING_DIM == 512


def test_embed_documents_dim_and_count() -> None:
    vectors = embed_documents(["火球术是三环法术", "隐形术是二环法术"])
    assert len(vectors) == 2
    assert all(len(vector) == EMBEDDING_DIM for vector in vectors)
    assert all(isinstance(value, float) for value in vectors[0])


def test_embed_query_dim() -> None:
    vector = embed_query("火球术的射程")
    assert len(vector) == EMBEDDING_DIM


def test_query_and_doc_channels_both_work() -> None:
    """查/文双通道均可用且维度正确。

    口径申报：拍板为「查询走 query_embed()、文档走 embed()，⛔ 不手动拼前缀」。
    实测 fastembed 0.8.0 对 bge-small-zh-v1.5 的 query_embed **未配置指令前缀**
    （基类直通 embed；官方模型卡注明 "Prefixes for queries/documents: not so
    necessary"），查/文不对称在该模型上为空操作——代码仍严格两通道调用，
    未来换带前缀模型即自动生效，故这里⛔ 不断言两者不同。
    """
    text = "火球术的射程是150尺"
    doc_vector = embed_documents([text])[0]
    query_vector = embed_query(text)
    assert len(doc_vector) == EMBEDDING_DIM
    assert len(query_vector) == EMBEDDING_DIM


def test_embed_documents_empty_noop() -> None:
    assert embed_documents([]) == []


def test_embed_query_blank_rejected() -> None:
    with pytest.raises(ValueError, match="不能为空"):
        embed_query("   ")
