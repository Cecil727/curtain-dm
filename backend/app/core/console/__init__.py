"""总控台 / 资源字典 core 编排层（架构文档 §4.1：api 层薄壳、业务逻辑在 core；排期 D4R1）。

组成：

- :mod:`app.core.console.error_codes`：本轮新增四码唯一出处（红线管控）；
- :mod:`app.core.console.prompts`：``app/templates/*.md`` 中文 prompt 加载与渲染（带缓存）；
- :mod:`app.core.console.corpus_assets`：随包语料 manifest 主源 + 资产路径；
- :mod:`app.core.console.knowledge`：单 scope 检索 + 总控台跨库 RRF 合并 + 上下文组装；
- :mod:`app.core.console.chat`：``console_chat`` 任务执行链（四事件零转换透传）；
- :mod:`app.core.console.rewrite`：``/api/dict/rewrite`` 的 prompt 组装与严格解析。

⛔ 本包不 import fastapi；⛔ 不含 HTTP 状态码（映射在 api 层）。
"""

from app.core.console import corpus_assets, knowledge, prompts, rewrite
from app.core.console.chat import (
    CONSOLE_CHAT_PAGE,
    EmitEvent,
    build_console_messages,
    run_console_chat,
)
from app.core.console.corpus_assets import (
    CorpusAssetError,
    CorpusAssetInfo,
    corpus_gpl_dir,
    global_corpus_db_path,
    manifest_path,
    read_corpus_assets,
)
from app.core.console.error_codes import (
    D4R1_ERROR_CODES,
    D4R1_ERROR_CODE_LABELS,
    ERROR_CODE_CORPUS_NOT_FOUND,
    ERROR_CODE_DICT_INVALID,
    ERROR_CODE_NOT_IMPLEMENTED,
    ERROR_CODE_RETRIEVAL_INVALID,
)
from app.core.console.knowledge import (
    CHANNEL_HYBRID,
    DEFAULT_TOP_K,
    EMPTY_CONTEXT_PLACEHOLDER,
    MAX_QUERY_CHARS,
    MAX_REWRITE_CHARS,
    MAX_TOP_K,
    MIN_TOP_K,
    SCOPES,
    SCOPES_IMPLEMENTED,
    SCOPE_GLOBAL,
    SCOPE_MODULE,
    SCOPE_NPC,
    ConsoleKnowledge,
    CorpusUnavailableError,
    KnowledgeHit,
    ScopeNotImplementedError,
    build_console_context,
    channel_of,
    global_corpus_path,
    module_kb_path,
    search_console_knowledge,
    search_scope,
)
from app.core.console.rewrite import (
    RewriteFormatError,
    RewriteResult,
    build_rewrite_messages,
    parse_rewrite_answer,
)

__all__ = [
    "CHANNEL_HYBRID",
    "CONSOLE_CHAT_PAGE",
    "D4R1_ERROR_CODES",
    "D4R1_ERROR_CODE_LABELS",
    "DEFAULT_TOP_K",
    "EMPTY_CONTEXT_PLACEHOLDER",
    "ERROR_CODE_CORPUS_NOT_FOUND",
    "ERROR_CODE_DICT_INVALID",
    "ERROR_CODE_NOT_IMPLEMENTED",
    "ERROR_CODE_RETRIEVAL_INVALID",
    "MAX_QUERY_CHARS",
    "MAX_REWRITE_CHARS",
    "MAX_TOP_K",
    "MIN_TOP_K",
    "SCOPES",
    "SCOPES_IMPLEMENTED",
    "SCOPE_GLOBAL",
    "SCOPE_MODULE",
    "SCOPE_NPC",
    "ConsoleKnowledge",
    "CorpusAssetError",
    "CorpusAssetInfo",
    "CorpusUnavailableError",
    "EmitEvent",
    "KnowledgeHit",
    "RewriteFormatError",
    "RewriteResult",
    "ScopeNotImplementedError",
    "build_console_context",
    "build_console_messages",
    "build_rewrite_messages",
    "channel_of",
    "corpus_assets",
    "corpus_gpl_dir",
    "global_corpus_db_path",
    "global_corpus_path",
    "knowledge",
    "manifest_path",
    "module_kb_path",
    "parse_rewrite_answer",
    "prompts",
    "read_corpus_assets",
    "rewrite",
    "run_console_chat",
    "search_console_knowledge",
    "search_scope",
]