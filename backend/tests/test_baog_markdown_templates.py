from pathlib import Path
import re

import pytest


TEMPLATES = Path(__file__).resolve().parents[1] / "app" / "templates"


@pytest.mark.parametrize("name", ["console_chat.md", "console_fallback.md"])
def test_console_prompts_encourage_markdown(name: str) -> None:
    template = (TEMPLATES / name).read_text(encoding="utf-8")
    assert "输出纯文本" not in template
    for phrase in (
        "界面已支持 Markdown 渲染",
        "表格",
        "关键数值与专名可加粗",
        "分级标题",
        "列表",
        "斜体",
        "短答案不必强行套用格式",
        "表格只在确有行列结构时使用",
    ):
        assert phrase in template
    assert re.findall(r"(?m)^([1-8])\. ", template) == list("12345678")
    assert template.count("{query}") == 1


def test_console_chat_markdown_keeps_source_and_context_contract() -> None:
    template = (TEMPLATES / "console_chat.md").read_text(encoding="utf-8")
    assert template.count("{context}") == 1
    assert template.count("{query}") == 1
    assert "以上列举均来源《5E万法大全》法术属性表" in template
    assert "列举型回答末尾另起一行" in template
    assert "不逐条标注" in template