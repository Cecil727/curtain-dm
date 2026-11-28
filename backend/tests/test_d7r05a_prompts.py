"""D7R0.5 包A：真实加载/渲染路径、沉浸条款及数值出口静态门。"""
from pathlib import Path
import re

import pytest

from app.core import memory_points, npc_chat, npc_roster
from app.core.console import prompts

TEMPLATES = Path(__file__).parents[1] / "app/templates"
TOKEN = re.compile(r"\{([a-z_]+)\}")
FROZEN = {
    "console_chat": ("context", "query"),
    "dict_rewrite": ("text", "hint"),
    **{f"npc_chat_{mode}": ("persona", "context", "history", "question", "module_name")
       for mode in ("normal", "prophecy", "soup")},
    "npc_memory_points": ("module_name", "character_name", "character_summary", "module_text"),
    "npc_assembly": ("module_name", "character_name", "character_summary", "memory_points", "module_text"),
}


@pytest.mark.parametrize("name", FROZEN)
def test_frozen_registration_and_actual_render(name):
    expected = FROZEN[name]
    values = {key: "fixture_" + key for key in expected}
    if name in ("console_chat", "dict_rewrite"):
        assert prompts.TEMPLATE_PLACEHOLDERS[name] == expected
        assert prompts.ALL_TEMPLATE_PLACEHOLDERS[name] == expected
        text = prompts.load_template(name)
        rendered = prompts.render_template(name, **values)
    elif name.startswith("npc_chat_"):
        mode = name.removeprefix("npc_chat_")
        assert npc_chat.TEMPLATE_PLACEHOLDERS[name + ".md"] == expected
        text = npc_chat.load_template(mode)
        rendered = npc_chat.render_prompt(mode, **(values | {"history": ""}))
    else:
        module = memory_points if name == "npc_memory_points" else npc_roster
        assert module.TEMPLATE_PLACEHOLDERS == expected
        text = (TEMPLATES / (name + ".md")).read_text(encoding="utf-8")
        rendered = module.render_prompt(*([] if key == "memory_points" else values[key] for key in expected))
    assert set(TOKEN.findall(text)) == set(expected)
    assert all(TOKEN.findall(text).count(key) == 1 for key in expected)
    assert not TOKEN.search(rendered)
    assert chr(8230) not in text
    assert not (TEMPLATES / (name + ".md")).read_bytes().startswith(b"\xef\xbb\xbf")


@pytest.mark.parametrize("mode", ("normal", "prophecy", "soup"))
def test_npc_fourth_wall_in_instruction_area(mode):
    text = npc_chat.load_template(mode)
    assert "第四面墙" in text
    assert text.index("第四面墙") < text.index("人格：")


@pytest.mark.parametrize("word", ("防御", "难度档位", "伤情", "单调", "元解说"))
def test_normal_mapping_and_priority(word):
    text = npc_chat.load_template("normal")
    assert word in text
    assert "优先级高于人格与对话历史" in text
    assert "以角色身份婉拒或含糊带过" in text


def test_prophecy_and_soup_existing_constraints():
    prophecy = npc_chat.load_template("prophecy")
    assert all(word in prophecy for word in ("模糊寓言", "禁止直答", "具体人名", "地名", "情节", "人设影响"))
    soup = npc_chat.load_template("soup")
    assert all(word in soup for word in ("「是。」", "「否。」", "「不重要。」", "单句硬约束", "禁止解释与扩写"))
    assert "此条不改变输出形式" in soup


def test_assembly_card_and_knowledge_boundary():
    text = (TEMPLATES / "npc_assembly.md").read_text(encoding="utf-8")
    assert "卡面文本沉浸口径" in text and "叙事化描述" in text
    assert "不得让角色获知未授予的知识" in text
    assert text.index("第四面墙") < text.index("候选姓名：")


def test_memory_stat_block_text_and_quote_have_separate_rules():
    text = (TEMPLATES / "npc_memory_points.md").read_text(encoding="utf-8")
    assert "叙事化收录" in text and "sourceQuote 不受本条影响" in text
    assert "可以包含数值行" in text and "不得改写、不得叙事化" in text
    assert text.index("严格采用保守口径") < text.index("stat block 收录口径") < text.index("只输出一个 JSON 对象")


def test_rewrite_exact_values_only_in_dm_reminder():
    text = prompts.load_template("dict_rewrite")
    assert "精确数值的唯一出口" in text
    assert "narrative 中零数值记号" in text
    assert "narrative 中不得出现精确数值、骰子表达式" in text
    assert "强度保持单调" in text and "精确数值清单不计入条数" in text
    assert "照抄原文" not in text


def test_console_complete_panel_exception_replaces_old_refusal():
    text = prompts.load_template("console_chat")
    assert "完整面板" in text and "不适用第四面墙" in text
    assert "不省略不换算" in text and "Markdown 表格" in text
    assert "提示他到知识库来源处查看" not in text
