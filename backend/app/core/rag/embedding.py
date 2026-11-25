"""
fastembed 向量化封装（RAG 技术方案 §4.2 / kb-spec §五，排期 D3-R1）。

口径（监督方拍板，⛔ 不可改）：

- 模型 ``BAAI/bge-small-zh-v1.5``，经 fastembed ``TextEmbedding``（ONNX Runtime，
  纯 CPU），⛔ 禁 PyTorch / sentence-transformers；
- 维度恒为 :data:`EMBEDDING_DIM` = 512（单点定义，全链路引用，⛔ 散落字面量）；
- **查/文不对称**：查询走 ``query_embed()``、文档走 ``embed()``（⛔ 不手动拼
  前缀）。⚠️ 实测 fastembed 0.8.0 对 bge-small-zh-v1.5 的 ``query_embed``
  **未配置指令前缀**（基类直通 ``embed``；官方模型卡注明 "Prefixes for
  queries/documents: not so necessary"），该模型上前缀为空操作；本模块仍严格
  两通道调用，未来换带前缀模型即自动生效（RAG 方案 §4.2 的「内置前缀」说法
  对该模型不成立，实测证伪，已申报）。

加载策略：

- **懒加载进程级单例**（首次调用才加载模型，避免 import 即下载 / 占内存）；
- 缓存目录显式传 ``cache_dir`` + ``FASTEMBED_CACHE_PATH`` 环境变量双保险；
  dev 默认 ``<仓库根>/.cache/fastembed``（生产随包方案 Day 9/10 定）；
- 加载 / 推理失败 = 带中文诊断的 ``RuntimeError``，⛔ 不静默回退。
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from fastembed import TextEmbedding

#: 嵌入模型名（fastembed 模型库注册名）
MODEL_NAME: Final[str] = "BAAI/bge-small-zh-v1.5"

#: 向量维度（bge-small-zh-v1.5 官方口径；⚠️ 旧方案 384 系笔误已勘误）
EMBEDDING_DIM: Final[int] = 512

# 文档模型权重、预处理或向量格式变化时递增，避免把旧向量视为相同输入的结果。
DOCUMENT_EMBEDDING_REVISION: Final[str] = f"{MODEL_NAME}:{EMBEDDING_DIM}:1"
# 去掉批次文档 ID 之前发布版本所用的文档嵌入模型。
LEGACY_DOCUMENT_EMBEDDING_REVISION: Final[str] = "BAAI/bge-small-zh-v1.5:512:1"

#: 模型缓存环境变量名（fastembed 官方口径）
CACHE_ENV_VAR: Final[str] = "FASTEMBED_CACHE_PATH"

#: dev 态默认模型缓存目录：``<仓库根>/.cache/fastembed``（本文件位于 backend/app/core/rag/ 下）
DEFAULT_CACHE_DIR: Final[Path] = Path(__file__).resolve().parents[4] / ".cache" / "fastembed"

_MODEL: TextEmbedding | None = None
_MODEL_LOCK: Final[threading.Lock] = threading.Lock()


def _load_model() -> TextEmbedding:
    """构造 fastembed 模型实例；任何失败都翻译成中文 RuntimeError。"""
    try:
        from fastembed import TextEmbedding
    except ImportError as exc:
        raise RuntimeError(
            "fastembed 未安装，向量化不可用。请在 backend/ 下执行 `uv sync` 安装依赖。"
        ) from exc

    os.environ.setdefault(CACHE_ENV_VAR, str(DEFAULT_CACHE_DIR))
    cache_dir = Path(os.environ[CACHE_ENV_VAR])
    try:
        return TextEmbedding(MODEL_NAME, cache_dir=str(cache_dir))
    except Exception as exc:
        raise RuntimeError(
            f"嵌入模型 {MODEL_NAME} 加载失败，向量化不可用。模型缓存目录：{cache_dir}；"
            "首次加载需联网下载模型（可设 HF_ENDPOINT=https://hf-mirror.com 走镜像）；"
            f"底层原因：{type(exc).__name__}"
        ) from exc


def get_embedding_model() -> TextEmbedding:
    """返回进程级模型单例（懒加载，线程安全）。"""
    global _MODEL
    if _MODEL is None:
        with _MODEL_LOCK:
            if _MODEL is None:
                _MODEL = _load_model()
    return _MODEL


def _to_vector(raw: object, *, label: str) -> list[float]:
    """把 fastembed 输出的 ndarray 转 float 列表并校验维度。"""
    vector = [float(value) for value in raw.tolist()]  # type: ignore[union-attr]
    if len(vector) != EMBEDDING_DIM:
        raise RuntimeError(
            f"{label}向量维度异常：实测 {len(vector)}，预期 {EMBEDDING_DIM}"
            f"（模型 {MODEL_NAME} 口径被破坏，请检查模型文件完整性）"
        )
    return vector


def embed_documents(texts: list[str]) -> list[list[float]]:
    """文档侧批量嵌入（**不加**查询指令前缀）。空列表是合法 no-op。"""
    if not texts:
        return []
    model = get_embedding_model()
    try:
        return [_to_vector(raw, label="文档") for raw in model.embed(texts)]
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(
            f"文档向量化失败（{len(texts)} 条）：{type(exc).__name__}"
        ) from exc


def embed_query(text: str) -> list[float]:
    """查询侧嵌入：走 ``query_embed``（内置 bge-zh 指令前缀，⛔ 不手动拼前缀）。"""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("查询文本不能为空")
    model = get_embedding_model()
    try:
        return _to_vector(next(model.query_embed(text)), label="查询")
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"查询向量化失败：{type(exc).__name__}") from exc


__all__ = [
    "CACHE_ENV_VAR",
    "DEFAULT_CACHE_DIR",
    "EMBEDDING_DIM",
    "MODEL_NAME",
    "embed_documents",
    "embed_query",
    "get_embedding_model",
]
