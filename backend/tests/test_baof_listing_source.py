"""包 F：法术列举三分支的单条来源契约与 prompt 条款。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.core.console import chat as chat_core
from app.core.console import knowledge as knowledge_core
from app.core.console.intent import SpellFilter


class _FakeCursor:
    def __init__(self, value: object) -> None:
        self.value = value

    def fetchone(self) -> tuple[object]:
        return (self.value,)

    def fetchall(self) -> list[dict[str, object]]:
        return self.value  # type: ignore[return-value]


class _FakeConnection:
    def __init__(self, count: int) -> None:
        self.count = count

    def __enter__(self) -> _FakeConnection:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def execute(self, sql: str, _params: object) -> _FakeCursor:
        if "COUNT(*)" in sql:
            return _FakeCursor(self.count)
        if self.count == 0:
            return _FakeCursor([])
        return _FakeCursor([{
            "zh_name": "火球术",
            "en_name": "Fireball",
            "level": "三环",
            "school": "塑能",
            "classes": "术 法",
            "casting_time": "动作",
            "source_book": "PHB24",
        }])


@pytest.mark.parametrize(
    ("spell_filter", "count", "filter_text", "shown"),
    [
        (SpellFilter(level=3), 1, "环阶=三环", 1),
        (SpellFilter(level=9), 0, "环阶=九环", 0),
        (SpellFilter(level=99), 0, "环阶 99 不在支持范围（0~9）", 0),
    ],
    ids=["normal", "zero_rows", "invalid_filter"],
)
def test_listing_branches_emit_one_four_key_reference(
    monkeypatch: pytest.MonkeyPatch,
    spell_filter: SpellFilter,
    count: int,
    filter_text: str,
    shown: int,
) -> None:
    """正常、零行、无法执行均经 SQL 入口及 done.result 投影为同一四键形状。"""
    monkeypatch.setattr(knowledge_core, "_require_global_corpus", lambda: None)
    monkeypatch.setattr(knowledge_core, "_has_table", lambda *_args: True)
    monkeypatch.setattr(knowledge_core, "db_connect", lambda *_args: _FakeConnection(count))

    listing = knowledge_core.search_spell_listing(spell_filter)
    assert listing.filter_text == filter_text
    assert listing.shown == shown
    result = chat_core._done_result(chat_core.DictionaryRoute(listing=listing), profile=None)
    references = result["references"]
    assert isinstance(references, list) and len(references) == 1
    reference = references[0]
    assert set(reference) == {"docId", "titlePath", "score", "scope"}
    assert reference == {
        "docId": "spell_meta",
        "titlePath": f"《5E万法大全》法术属性表（筛选条件：{filter_text}）",
        "score": 1.0,
        "scope": "global",
    }
    assert isinstance(reference["docId"], str)
    assert isinstance(reference["titlePath"], str)
    assert isinstance(reference["score"], float)
    assert isinstance(reference["scope"], str)
    assert "《5E万法大全》法术属性表" in listing.context
    assert result["intent"] == "dictionary"


def test_listing_prompt_has_source_exception_and_placeholders() -> None:
    template = (
        Path(__file__).resolve().parents[1] / "app" / "templates" / "console_chat.md"
    ).read_text(encoding="utf-8")
    assert "以上列举均来源《5E万法大全》法术属性表" in template
    assert "列举型回答末尾另起一行" in template
    assert "不逐条标注" in template
    assert template.count("{context}") == 1
    assert template.count("{query}") == 1
    assert re.findall(r"(?m)^([1-8])\. ", template) == list("12345678")