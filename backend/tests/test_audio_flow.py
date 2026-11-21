"""音频改写与双通道计数；所有 LLM 与检索命中均为合成值。"""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, call
from urllib.parse import quote_plus

import pytest

from app.core import config
from app.core.audio import prompts, service
from app.core.llm import ChatResult, LlmError
from app.core.rag.retrieval import SearchHit


def setup_flow(monkeypatch, channels=(("fts", "vec"),), score=0.033):
    monkeypatch.setattr(service, "presets", lambda: {"presets": [{"category": "战斗", "tags": ["Boss战"]}]})
    hits = [SearchHit(i, str(i), 0, "正文", "曲库", score, frozenset(value))
            for i, value in enumerate(channels)]
    tracks = [{"score": hit.score} for hit in hits]
    seen = []
    def retrieve(query, top_k):
        seen.append((query, top_k))
        return tracks[:top_k], hits[:top_k]
    monkeypatch.setattr(service, "_retrieve", retrieve)
    return seen


@pytest.mark.parametrize("channels", [(("fts", "vec"),), (("fts",),), (("vec",),), ()])
def test_preset_only_never_calls_llm(data_dir, monkeypatch, channels):
    seen = setup_flow(monkeypatch, channels)
    llm = AsyncMock(side_effect=AssertionError("preset-only reached LLM"))
    monkeypatch.setattr(service, "complete", llm)
    result = asyncio.run(service.search(category="战斗", tag_l2="Boss战"))
    assert result["rewrite"] is None
    assert seen == [("类别：战斗｜二级标签：Boss战", 5)]
    expected = not channels or sum({"fts", "vec"} <= set(value) for value in channels) < config.DEFAULT_AUDIO_MIN_HYBRID_HITS
    assert result["fallback"]["triggered"] == expected
    llm.assert_not_called()


def test_category_only_query(data_dir, monkeypatch):
    seen = setup_flow(monkeypatch)
    asyncio.run(service.search(category="战斗"))
    assert seen == [("类别：战斗", 5)]


def test_rewrite_query_and_config_immediate(data_dir, monkeypatch):
    seen = setup_flow(monkeypatch, score=0.001)
    llm = AsyncMock(return_value='{"featureWords":["低音","女声"],"query":"阴暗女声慢速"}')
    monkeypatch.setattr(service, "complete", llm)
    config.patch_config(config.AppConfigPatch(audioMinHybridHits=1))
    result = asyncio.run(service.search(category="战斗", free_text="更阴暗一点带女声吟唱", top_k=3))
    assert result["rewrite"] == {"featureWords": ["低音", "女声"], "query": "阴暗女声慢速"}
    assert seen == [("阴暗女声慢速", 3)]
    assert result["fallback"]["triggered"] is False
    llm.assert_awaited_once()
    config.patch_config(config.AppConfigPatch(audioMinHybridHits=2))
    llm.side_effect = ['{"featureWords":["低音"],"query":"阴暗"}', '{"items":[]}']
    assert asyncio.run(service.search(category="战斗", free_text="阴暗"))["fallback"]["triggered"]
    assert config.load_config().audio_min_hybrid_hits == 2
    assert config.get_public_config().model_dump(by_alias=True)["audioMinHybridHits"] == 2
    assert json.loads(config.get_config_path().read_text(encoding="utf-8"))["audioMinHybridHits"] == 2


@pytest.mark.parametrize("channels", [(("vec",),), ()])
def test_fallback_search_url(data_dir, monkeypatch, channels):
    setup_flow(monkeypatch, channels)
    llm = AsyncMock(side_effect=['{"featureWords":["爵士"],"query":"摇摆爵士"}',
        '{"items":[{"name":"Take Five","keywords":"Dave Brubeck 爵士 & live"}]}'])
    monkeypatch.setattr(service, "complete", llm)
    result = asyncio.run(service.search(category="战斗", free_text="爵士"))
    fallback = result["fallback"]
    assert fallback["triggered"] and len(fallback["items"]) <= 5
    assert fallback["items"][0]["searchUrl"] == "https://search.bilibili.com/all?keyword=" + quote_plus("Dave Brubeck 爵士 & live")
    assert "次级｜可能非免费｜未验证" in fallback["notice"]
    assert llm.await_count == 2


@pytest.mark.parametrize("error", [LlmError("LLM_NETWORK_ERROR", "网络异常"),
    LlmError("LLM_UPSTREAM_ERROR", "上游异常"), prompts.AudioFormatError("格式错误")])
def test_fallback_failure_degrades(data_dir, monkeypatch, error):
    setup_flow(monkeypatch, ())
    llm = AsyncMock(side_effect=['{"featureWords":["爵士"],"query":"爵士"}', error])
    monkeypatch.setattr(service, "complete", llm)
    fallback = asyncio.run(service.search(category="战斗", free_text="爵士"))["fallback"]
    assert fallback["triggered"] and fallback["items"] == []
    assert "暂不可用" in fallback["notice"]


@pytest.mark.parametrize("content", ["plain text", "[]", "{}", '{"featureWords":"女声","query":"阴暗"}',
    '{"featureWords":[],"query":"阴暗"}', '{"featureWords":["女声"],"query":" "}',
    '{"featureWords":["女声"],"query":"阴暗","extra":1}'])
def test_rewrite_format_errors(data_dir, monkeypatch, content):
    setup_flow(monkeypatch)
    monkeypatch.setattr(service, "complete", AsyncMock(return_value=content))
    with pytest.raises(LlmError) as caught:
        asyncio.run(service.search(category="战斗", free_text="女声"))
    assert caught.value.code == "LLM_UPSTREAM_ERROR"


@pytest.mark.parametrize("content", ['{"items":{}}', '{"items":[{"name":"a"}]}',
    json.dumps({"items": [{"name": "a", "keywords": "b"}] * 6}),
    '{"items":[{"name":"a","keywords":" ","url":"bad"}]}'])
def test_fallback_strict_format(content):
    with pytest.raises(prompts.AudioFormatError):
        prompts.parse_fallback(content)


def test_templates_and_fences():
    for name in ("audio_rewrite", "audio_fallback"):
        message = prompts.messages(name, {"freeText": "音乐"})[0]
        assert "{request}" not in message["content"] and "严格 JSON" in message["content"]
    assert prompts.parse_rewrite('```json\n{"featureWords":["女声"],"query":"阴暗"}\n```')["query"] == "阴暗"


@pytest.mark.parametrize("channels,minimum,score,top_k,triggered", [
    ((("fts", "vec"),), 1, 0.001, 5, False),
    ((("vec",),), 1, 0.99, 5, True),
    ((("fts",),), 1, 0.99, 5, True),
    ((("fts",), ("vec",)), 1, 0.99, 5, True),
    ((("fts", "vec"), ("fts", "vec")), 2, 0.001, 5, False),
    ((("fts", "vec"), ("vec",)), 2, 0.99, 5, True),
    ((("vec",),), 0, 0.001, 5, False),
    ((), 0, 0.99, 5, True),
    ((("vec",), ("fts", "vec")), 1, 0.99, 1, True),
])
def test_hybrid_count_rule(data_dir, monkeypatch, channels, minimum, score, top_k, triggered):
    setup_flow(monkeypatch, channels, score)
    config.patch_config(config.AppConfigPatch(audioMinHybridHits=minimum))
    llm = AsyncMock(side_effect=['{"featureWords":["爵士"],"query":"爵士摇摆"}', '{"items":[]}'])
    monkeypatch.setattr(service, "complete", llm)
    result = asyncio.run(service.search(category="战斗", free_text="爵士摇摆", top_k=top_k))
    assert result["fallback"]["triggered"] is triggered
    assert llm.await_count == (2 if triggered else 1)


@pytest.mark.parametrize("name,content", [
    ("audio_rewrite", '{"featureWords":["女声"],"query":"阴暗女声"}'),
    ("audio_fallback", '{"items":[{"name":"Take Five","keywords":"爵士"}]}'),
])
def test_complete_rescues_length_once(monkeypatch, name, content):
    chat = AsyncMock(side_effect=[
        ChatResult("", "length", None, "mock"),
        ChatResult(content, "stop", None, "mock"),
    ])
    monkeypatch.setattr(service, "build_client", lambda: SimpleNamespace(chat=chat))
    request = {"freeText": "音乐"}
    result = asyncio.run(service.complete(name, request))
    assert result == content
    if name == "audio_rewrite":
        assert prompts.parse_rewrite(result)["query"] == "阴暗女声"
    else:
        assert prompts.parse_fallback(result)[0]["name"] == "Take Five"
    messages = prompts.messages(name, request)
    assert service.AUDIO_COMPLETE_MAX_TOKENS == 4096
    assert chat.await_args_list == [
        call(messages, max_tokens=4096),
        call(messages, max_tokens=12288, total_timeout_seconds=240),
    ]


@pytest.mark.parametrize("name", ["audio_rewrite", "audio_fallback"])
def test_complete_repeated_length_is_explicit_error(monkeypatch, name):
    # 即便截断响应看似合法，也必须按结束原因显式失败；不再发第三次调用。
    chat = AsyncMock(side_effect=[
        ChatResult("", "length", None, "mock"),
        ChatResult('{"items":[]}', "length", None, "mock"),
    ])
    monkeypatch.setattr(service, "build_client", lambda: SimpleNamespace(chat=chat))
    with pytest.raises(prompts.AudioFormatError, match="仍被截断"):
        asyncio.run(service.complete(name, {"freeText": "音乐"}))
    assert chat.await_count == 2
    assert chat.await_args.kwargs == {"max_tokens": 12288, "total_timeout_seconds": 240}


@pytest.mark.parametrize("stage", ["rewrite", "fallback"])
def test_repeated_length_preserves_search_error_contract(data_dir, monkeypatch, stage):
    setup_flow(monkeypatch, ())
    outcomes = [ChatResult("", "length", None, "mock")] * 2
    if stage == "fallback":
        outcomes.insert(0, ChatResult(
            '{"featureWords":["爵士"],"query":"爵士摇摆"}', "stop", None, "mock",
        ))
    chat = AsyncMock(side_effect=outcomes)
    monkeypatch.setattr(service, "build_client", lambda: SimpleNamespace(chat=chat))
    if stage == "rewrite":
        with pytest.raises(LlmError) as caught:
            asyncio.run(service.search(category="战斗", free_text="爵士"))
        assert caught.value.code == "LLM_UPSTREAM_ERROR"
    else:
        result = asyncio.run(service.search(category="战斗", free_text="爵士"))
        assert result["rewrite"]["query"] == "爵士摇摆"
        assert result["fallback"]["triggered"] is True
        assert result["fallback"]["items"] == []
        assert "暂不可用" in result["fallback"]["notice"]
    assert chat.await_count == (2 if stage == "rewrite" else 3)
    assert chat.await_args.kwargs == {"max_tokens": 12288, "total_timeout_seconds": 240}



@pytest.mark.parametrize("tracks,free_text,weak_match", [
    ([{"channel": "hybrid", "category": "战斗", "tagL2": "Boss战"}], "更史诗一点 BGM", False),
    ([{"channel": "vec", "category": "战斗", "tagL2": "Boss战"}], "更史诗一点 BGM", True),
    ([{"channel": "hybrid", "category": "情绪", "tagL2": "Boss战"}], "更史诗一点 BGM", True),
    ([{"channel": "hybrid", "category": "战斗", "tagL2": "追逐战"}], "更史诗一点 BGM", True),
    ([{"channel": "hybrid", "category": "战斗", "tagL2": "Boss战"}], "不要铜管", True),
    ([], "更史诗一点 BGM", True),
])
def test_local_search_returns_tracks_and_explicit_web_link_without_llm(data_dir, monkeypatch, tracks, free_text, weak_match):
    setup_flow(monkeypatch)
    local = AsyncMock(side_effect=AssertionError("local-only reached LLM"))
    monkeypatch.setattr(service, "complete", local)
    calls = []

    def retrieve(query, top_k, *, fts_query):
        calls.append((query, top_k, fts_query))
        return tracks, []

    monkeypatch.setattr(service, "_retrieve", retrieve)
    result = asyncio.run(service.search(category="战斗", tag_l2="Boss战", free_text=free_text, local_only=True))
    assert result["tracks"] == tracks
    assert result["fallback"]["triggered"] is weak_match
    expected_style = "史诗" if free_text.startswith("更") else "不要铜管"
    expected_fts = "史诗" if free_text.startswith("更") else "铜管"
    assert calls == [(f"战斗 Boss战 {expected_style}", 10, expected_fts)]
    item, = result["fallback"]["items"]
    assert item["searchUrl"] == "https://search.bilibili.com/all?keyword=" + quote_plus(f"战斗 Boss战 {expected_style} 配乐")
    local.assert_not_called()


def test_local_generic_text_uses_normal_preset_search(data_dir, monkeypatch):
    setup_flow(monkeypatch)
    calls = []

    def retrieve(query, top_k, *, fts_query):
        calls.append((query, top_k, fts_query))
        return [], []

    monkeypatch.setattr(service, "_retrieve", retrieve)
    result = asyncio.run(service.search(category="战斗", free_text="BGM 音乐", local_only=True))
    assert calls == [("类别：战斗", 5, None)]
    assert result["rewrite"] is None
    assert result["fallback"]["items"][0]["keywords"] == "战斗 配乐"



def test_local_style_prioritizes_the_selected_preset_before_truncating(data_dir, monkeypatch):
    setup_flow(monkeypatch)
    cross = {"category": "情绪", "tagL2": "庄严史诗", "channel": "hybrid"}
    same = {"category": "战斗", "tagL2": "追逐战", "channel": "vec"}
    exact = {"category": "战斗", "tagL2": "Boss战", "channel": "hybrid"}
    monkeypatch.setattr(service, "_retrieve", lambda *args, **kwargs: ([cross, same, exact], []))

    result = asyncio.run(service.search(category="战斗", tag_l2="Boss战", free_text="史诗", top_k=2, local_only=True))

    assert result["tracks"] == [exact, same]
    assert result["fallback"]["triggered"] is False
