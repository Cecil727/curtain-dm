"""官方端点思考控制与响应判定；纯函数，零网络。"""
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

REASONING_VENDORS: dict[str, Callable[[int], dict[str, Any]]] = {
    # DeepSeek Chat Completions 使用 effort，不支持这里原先传入的硬预算。
    # low 保留推理能力并减少交互任务把输出额度全部耗在思考上的风险。
    "api.deepseek.com": lambda _n: {"thinking": {"type": "enabled"}, "reasoning_effort": "low"},
    "dashscope.aliyuncs.com": lambda n: {"enable_thinking": True, "thinking_budget": n},
}

def build_thinking_payload(base_url: str, max_tokens: int | None) -> dict | None:
    """精确匹配官方 host；DashScope 分配半额预算，DeepSeek 使用 low effort。

    effort 不是 token 硬上限，调用方仍必须处理 length / 无正文终局。
    https://api-docs.deepseek.com/guides/thinking_mode/
    """
    if max_tokens is None or max_tokens // 2 < 1:
        return None
    builder = REASONING_VENDORS.get(urlsplit(base_url.strip()).hostname or "")
    return None if builder is None else builder(max_tokens // 2)

def is_reasoning_message(raw_message: dict) -> bool:
    """唯一信号为非空 reasoning_content，不按模型名猜测。"""
    value = raw_message.get("reasoning_content")
    return isinstance(value, str) and bool(value.strip())

def build_console_reasoning_payload(
    base_url: str, mode: str, max_tokens: int | None,
) -> dict | None:
    """总控台按阶段控制；未知兼容端点不猜测供应商扩展参数。

    lookup 用于分类和直接查询，analysis 保留低强度思考。
    与既有生成预算函数分开，避免改变 NPC / 备团任务行为。
    """
    host = urlsplit(base_url.strip()).hostname or ""
    if host == "api.deepseek.com":
        return ({"thinking": {"type": "disabled"}} if mode == "lookup" else
                {"thinking": {"type": "enabled"}, "reasoning_effort": "low"})
    if host == "dashscope.aliyuncs.com":
        if mode == "lookup":
            return {"enable_thinking": False}
        return build_thinking_payload(base_url, max_tokens) or {"enable_thinking": True}
    return None


__all__ = ["REASONING_VENDORS", "build_thinking_payload", "build_console_reasoning_payload", "is_reasoning_message"]
