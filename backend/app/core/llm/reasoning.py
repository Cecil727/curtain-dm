"""官方端点思考预算与响应判定；纯函数，零网络。"""
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

REASONING_VENDORS: dict[str, Callable[[int], dict[str, Any]]] = {
    "api.deepseek.com": lambda n: {"thinking": {"type": "enabled", "budget_tokens": n}},
    "dashscope.aliyuncs.com": lambda n: {"enable_thinking": True, "thinking_budget": n},
}

def build_thinking_payload(base_url: str, max_tokens: int | None) -> dict | None:
    """已收录官方 host 按实际输出额度的一半分配预算。"""
    if max_tokens is None or max_tokens // 2 < 1:
        return None
    builder = REASONING_VENDORS.get(urlsplit(base_url.strip()).hostname or "")
    return None if builder is None else builder(max_tokens // 2)

def is_reasoning_message(raw_message: dict) -> bool:
    """唯一信号为非空 reasoning_content，不按模型名猜测。"""
    value = raw_message.get("reasoning_content")
    return isinstance(value, str) and bool(value.strip())

__all__ = ["REASONING_VENDORS", "build_thinking_payload", "is_reasoning_message"]
