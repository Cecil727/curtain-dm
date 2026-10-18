"""音频模板与严格 JSON 契约；不扩展冻结的 console 模板登记表。"""

import json
import re
from functools import lru_cache

from app.core.console.prompts import templates_dir


class AudioFormatError(Exception):
    """上游输出不符合音频 JSON 契约。"""


@lru_cache(maxsize=2)
def load_template(name: str) -> str:
    if name not in {"audio_rewrite", "audio_fallback"}:
        raise ValueError("未知音频模板")
    template = (templates_dir() / f"{name}.md").read_text(encoding="utf-8")
    if "{request}" not in template:
        raise ValueError("音频模板缺少 request 占位符")
    return template


def messages(name: str, request: dict) -> list[dict[str, str]]:
    return [{"role": "user", "content": load_template(name).replace(
        "{request}", json.dumps(request, ensure_ascii=False),
    )}]


def parse_object(content: str, keys: set[str]) -> dict:
    """仅容忍整段 JSON 的代码栅栏；不截取自由文本。"""
    try:
        if not isinstance(content, str):
            raise ValueError("非字符串")
        candidate = content.strip()
        candidate = re.sub(r"\A```(?:json)?\s*\n|\n```\Z", "", candidate).strip()
        obj = json.loads(candidate)
        if not isinstance(obj, dict) or set(obj) != keys:
            raise ValueError("字段不符")
        return obj
    except (ValueError, TypeError) as exc:
        raise AudioFormatError("上游返回不符合音频严格 JSON 契约") from exc


def parse_rewrite(content: str) -> dict:
    obj = parse_object(content, {"featureWords", "query"})
    words, query = obj["featureWords"], obj["query"]
    if (not isinstance(words, list) or not words
            or any(not isinstance(word, str) or not word.strip() for word in words)
            or not isinstance(query, str) or not query.strip()):
        raise AudioFormatError("上游缺少非空 featureWords 数组或 query 字符串")
    return {"featureWords": [word.strip() for word in words], "query": query.strip()}


def parse_fallback(content: str) -> list[dict]:
    items = parse_object(content, {"items"})["items"]
    if not isinstance(items, list) or len(items) > 5:
        raise AudioFormatError("上游 items 必须是至多五条的数组")
    for item in items:
        if (not isinstance(item, dict) or set(item) != {"name", "keywords"}
                or any(not isinstance(value, str) or not value.strip() for value in item.values())):
            raise AudioFormatError("上游次级推荐缺少 name 或 keywords 字符串")
    return [{key: value.strip() for key, value in item.items()} for item in items]
