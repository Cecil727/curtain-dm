"""
RAG 检索公共底座（架构文档 §4.3 / RAG 技术方案 v1.2 / kb-spec v0.1.2，排期 D3-R1）。

core 级公共服务，⛔ 不 import fastapi、无 HTTP / 错误码概念；数据库访问一律经
:mod:`app.db` 公共层（短连接 + 一库一文件 + 拒绝 ATTACH），⛔ 不裸 sqlite3.connect、
⛔ 不自拼路径。

组成：

- :mod:`app.core.rag.embedding`：fastembed（bge-small-zh-v1.5，ONNX）懒加载单例，
  查/文不对称嵌入（query 走 ``query_embed`` 内置前缀，doc 不加）；
- :mod:`app.core.rag.chunking`：切块定案实现（400 字上限 / 语义边界优先 /
  overlap 40 仅硬切 / small-to-big 阈值 4000 字）；
- :mod:`app.core.rag.store`：三表联动入库原语（chunks + vec_index + fts_index，
  doc_id 幂等跳过，分批 commit），单库作用域参数化；
- :mod:`app.core.rag.retrieval`：单库混合检索（BM25 ∪ KNN，RRF 合并去重）+
  small-to-big 上下文组装；**跨库合并**（D4R1）由纯函数 :func:`merge_ranked` 提供
  （rank-based RRF，caller 负责单库分查 —— ⛔ 不 ATTACH / 不跨库 JOIN）。
"""

from app.core.rag.chunking import BIG_DOC_THRESHOLD, Chunk, chunk_text, is_big_aggregate
from app.core.rag.embedding import EMBEDDING_DIM, embed_documents, embed_query
from app.core.rag.retrieval import (
    CONTEXT_HEADER,
    FusedHit,
    SearchHit,
    build_context,
    merge_ranked,
    search,
)
from app.core.rag.store import DocumentInput, IngestResult, register_documents

__all__ = [
    "BIG_DOC_THRESHOLD",
    "CONTEXT_HEADER",
    "EMBEDDING_DIM",
    "Chunk",
    "DocumentInput",
    "FusedHit",
    "IngestResult",
    "SearchHit",
    "build_context",
    "chunk_text",
    "embed_documents",
    "embed_query",
    "is_big_aggregate",
    "merge_ranked",
    "register_documents",
    "search",
]
