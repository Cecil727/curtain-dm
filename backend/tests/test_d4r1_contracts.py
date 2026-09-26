"""D4R1：契约防漂移（四新码表 / scope / topK 上限 / 模板占位 / core 红线）。"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import get_args

import pytest
from pydantic import ValidationError

from app.api.modules import console as console_api
from app.api.modules import dict as dict_api
from app.api.modules import retrieval as retrieval_api
from app.api.modules import tasks as tasks_api
from app.core import tasks as tasks_core
from app.core.console import error_codes, knowledge, prompts

#: 本轮新增错误码的**冻结清单**（红线管控：恰四个，\u26d4 不得增删）
EXPECTED_D4R1_CODES = (
    "RETRIEVAL_INVALID",
    "DICT_INVALID",
    "NOT_IMPLEMENTED",
    "CORPUS_NOT_FOUND",
)


def test_exactly_four_new_error_codes() -> None:
    """红线 1：D4R1 只新增四个错误码（表 + 标签 + api 引用同一份常量）。"""
    assert error_codes.D4R1_ERROR_CODES == EXPECTED_D4R1_CODES
    assert len(set(EXPECTED_D4R1_CODES)) == 4
    assert set(error_codes.D4R1_ERROR_CODE_LABELS) == set(EXPECTED_D4R1_CODES)
    assert retrieval_api.ERROR_CODE_RETRIEVAL_INVALID == "RETRIEVAL_INVALID"
    assert retrieval_api.ERROR_CODE_NOT_IMPLEMENTED == "NOT_IMPLEMENTED"
    assert retrieval_api.ERROR_CODE_CORPUS_NOT_FOUND == "CORPUS_NOT_FOUND"
    assert dict_api.ERROR_CODE_DICT_INVALID == "DICT_INVALID"


def test_scope_literals_match_core_registry() -> None:
    """HTTP ``scope`` 枚举与 core 的 SCOPES 同源（防漂移）。"""
    assert set(get_args(retrieval_api.SearchScope)) == set(knowledge.SCOPES)
    assert set(knowledge.SCOPES_IMPLEMENTED) < set(knowledge.SCOPES)
    assert set(knowledge.SCOPES) - set(knowledge.SCOPES_IMPLEMENTED) == {"npc"}


def test_topk_and_length_limits_are_single_sourced() -> None:
    """topK / 字数上限来自 core 单点常量，且被各请求模型真实采用（行为级断言）。"""
    assert (knowledge.MIN_TOP_K, knowledge.MAX_TOP_K, knowledge.DEFAULT_TOP_K) == (1, 20, 8)
    assert knowledge.MAX_QUERY_CHARS == 4000
    assert knowledge.MAX_REWRITE_CHARS == 8000

    assert retrieval_api.RetrievalSearchRequest(query="x").top_k == knowledge.DEFAULT_TOP_K
    retrieval_api.RetrievalSearchRequest(query="x", topK=knowledge.MAX_TOP_K)
    with pytest.raises(ValidationError):
        retrieval_api.RetrievalSearchRequest(query="x", topK=knowledge.MAX_TOP_K + 1)
    retrieval_api.RetrievalSearchRequest(query="y" * knowledge.MAX_QUERY_CHARS)
    with pytest.raises(ValidationError):
        retrieval_api.RetrievalSearchRequest(query="y" * (knowledge.MAX_QUERY_CHARS + 1))

    assert console_api.ConsoleChatRequest(query="x").top_k == knowledge.DEFAULT_TOP_K
    with pytest.raises(ValidationError):
        console_api.ConsoleChatRequest(query="x", topK=0)
    dict_api.DictRewriteRequest(text="z" * knowledge.MAX_REWRITE_CHARS)
    with pytest.raises(ValidationError):
        dict_api.DictRewriteRequest(text="z" * (knowledge.MAX_REWRITE_CHARS + 1))


def test_console_chat_params_share_core_limits() -> None:
    """``console_chat`` 的 params 契约与 HTTP 面同源（同一份上限常量）。"""
    assert isinstance(
        tasks_core.validate_task_params("console_chat", {"query": "\u706b\u7403\u672f"}),
        tasks_core.ConsoleChatParams,
    )
    with pytest.raises(tasks_core.TaskInvalidError):
        tasks_core.validate_task_params(
            "console_chat", {"query": "\u706b\u7403\u672f", "topK": knowledge.MAX_TOP_K + 1}
        )
    with pytest.raises(tasks_core.TaskInvalidError):
        tasks_core.validate_task_params(
            "console_chat", {"query": "y" * (knowledge.MAX_QUERY_CHARS + 1)}
        )


def test_task_kind_registry_is_complete() -> None:
    """kind 三件套齐全：TASK_KINDS 与 params 注册表一一对应，且 api 枚举同步。"""
    assert "console_chat" in tasks_core.TASK_KINDS
    assert set(tasks_core.TASK_KINDS) == set(get_args(tasks_core.TaskKind))
    assert set(tasks_core.TASK_KINDS) == set(
        get_args(tasks_api.CreateTaskRequest.model_fields["kind"].annotation)
    )
    assert console_api.CONSOLE_CHAT_KIND in tasks_core.TASK_KINDS


def test_prompt_templates_are_loadable_and_renderable() -> None:
    """两份 prompt 模板可加载、占位符齐全、渲染后占位符不残留。"""
    assert set(prompts.TEMPLATE_PLACEHOLDERS) == {"console_chat", "dict_rewrite"}

    console_prompt = prompts.render_template(
        prompts.TEMPLATE_CONSOLE_CHAT,
        context="[背景知识]\n1.\uff08来源：玩家手册）",
        query="\u706b\u7403\u672f\u5c04\u7a0b\uff1f",
    )
    assert "\u706b\u7403\u672f\u5c04\u7a0b\uff1f" in console_prompt
    assert "{context}" not in console_prompt and "{query}" not in console_prompt

    rewrite_template = prompts.load_template(prompts.TEMPLATE_DICT_REWRITE)
    assert "narrative" in rewrite_template and "dmReminder" in rewrite_template
    rewrite_prompt = prompts.render_template(
        prompts.TEMPLATE_DICT_REWRITE, text="\u539f\u6587", hint="\uff08\u65e0\uff09"
    )
    assert "\u539f\u6587" in rewrite_prompt
    assert "{text}" not in rewrite_prompt and "{hint}" not in rewrite_prompt


def _imports_fastapi(path: Path) -> bool:
    """AST 检查：是否真正 import fastapi（docstring 里的提及不算）。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name.split(".")[0] == "fastapi" for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] == "fastapi":
                return True
    return False


def test_core_console_layer_never_imports_fastapi() -> None:
    """红线 5：core 层不得 import fastapi（api 层薄壳）。"""
    console_dir = Path(knowledge.__file__).resolve().parent
    offenders = [
        path.name for path in sorted(console_dir.glob("*.py")) if _imports_fastapi(path)
    ]
    assert offenders == [], f"core/console 存在 fastapi 导入：{offenders}"