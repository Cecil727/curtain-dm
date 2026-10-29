"""分类无思考与正文分配：真实任务 / HTTP 序列化，全部使用离线合成数据。"""
import asyncio
import json

import httpx
import pytest

from app.core import config, tasks
from app.core.console import chat, intent, knowledge, session_store
from app.core.llm import LlmClient
from app.core.llm.reasoning import build_console_reasoning_payload


@pytest.mark.parametrize("value", [None, "", "high", "LOOKUP", [], {}, 1, True])
def test_bad_optional_mode_keeps_route_and_uses_analysis(value):
    decision = intent.parse_intent_decision(json.dumps({"intent": "dictionary",
        "answerMode": value, "retrievalQueries": ["合成词条"]}))
    assert decision.intent == "dictionary" and not decision.degraded
    assert decision.retrieval_queries == ("合成词条",)
    assert decision.answer_mode == "analysis"


@pytest.mark.parametrize("query,history,expected", [
    ("火球术射程", [], "lookup"),
    ("列出法师三环法术", [], "lookup"),
    ("给我绿龙雏龙完整面板", [], "lookup"),
    ("介绍合成人物的背景", [], "lookup"),
    ("四个1级职业打得过绿龙吗", [], "analysis"),
    ("这个队伍组合的优劣", [], "analysis"),
    ("如何避免团灭", [], "analysis"),
    ("计算豁免失败概率", [], "analysis"),
    ("那他呢", [{"role": "user", "content": "前文"}], "analysis"),
    ("再判断判断", [{"role": "assistant", "content": "前文"}], "analysis"),
])
def test_code_guard_preserves_complex_or_ambiguous_questions(query, history, expected):
    decision = intent.IntentDecision("dictionary", answer_mode="lookup")
    assert intent.select_answer_mode(decision, query=query, history=history) == expected


@pytest.mark.parametrize("base,mode,limit,expected", [
    ("https://API.DEEPSEEK.COM:443/v1", "lookup", 8192, {"thinking": {"type": "disabled"}}),
    ("https://api.deepseek.com", "analysis", None, {"thinking": {"type": "enabled"}, "reasoning_effort": "low"}),
    ("https://dashscope.aliyuncs.com/compatible-mode/v1", "lookup", None, {"enable_thinking": False}),
    ("https://dashscope.aliyuncs.com", "analysis", 8192, {"enable_thinking": True, "thinking_budget": 4096}),
    ("https://dashscope.aliyuncs.com", "analysis", None, {"enable_thinking": True}),
    ("https://proxy.example.com/v1", "lookup", 8192, None),
    ("https://api.deepseek.com.proxy.example.com", "analysis", 8192, None),
])
def test_phase_payloads_only_target_known_hosts(base, mode, limit, expected):
    assert build_console_reasoning_payload(base, mode, limit) == expected


@pytest.mark.parametrize("mode,query,with_history,expected", [
    ("lookup", "火球术射程", False, "lookup"),
    ("lookup", "给我绿龙完整面板", False, "lookup"),
    ("analysis", "四职业面对绿龙", False, "analysis"),
    ("lookup", "四职业组合的风险", False, "analysis"),
    ("lookup", "那他们呢", True, "analysis"),
    (None, "火球术射程", False, "analysis"),
    ("bad-json", "合成问题", False, "analysis"),
])
def test_task_sends_one_non_thinking_classification_and_selected_body(
    data_dir, client, monkeypatch, mode, query, with_history, expected,
):
    profile = "模式分配"
    config.create_profile(profile)
    config.set_active_profile(profile)
    config.patch_config(config.AppConfigPatch.model_validate({
        "llm": {"global": {"baseUrl": "https://api.deepseek.com", "model": "deepseek-flash",
                            "apiKey": "synthetic-key", "reasoningModel": None}},
        "generation": {"consoleMaxTokens": 24576},
    }))
    if with_history:
        session_store.append_messages(profile, session_store.build_turn("前文问题", content="前文回答"))
    before = config.get_config_path().read_bytes()
    requests = []

    def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        if not body["stream"]:
            decision = {"intent": "dictionary", "retrievalQueries": ["合成词条"]}
            if mode is not None:
                decision["answerMode"] = mode
            content = "invalid json" if mode == "bad-json" else json.dumps(decision)
            return httpx.Response(200, json={"choices": [{"message": {"content": content},
                "finish_reason": "stop"}], "model": "fake"})
        chunks = []
        if body.get("thinking", {}).get("type") == "enabled":
            chunks.append({"choices": [{"delta": {"reasoning_content": "合成思考"}, "finish_reason": None}]})
        chunks.extend([
            {"choices": [{"delta": {"content": "合成正文"}, "finish_reason": None}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}],
             "usage": {"prompt_tokens": 30, "completion_tokens": 10}},
        ])
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
            text="".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks) + "data: [DONE]\n\n")

    async def route(decision, **kwargs):
        return (chat.FallbackRoute() if decision.degraded else
                chat.DictionaryRoute(knowledge=knowledge.ConsoleKnowledge(hits=(), global_hits=(), module_hits=())))
    monkeypatch.setattr(chat, "resolve_route", route)
    monkeypatch.setattr(chat, "build_console_context", lambda *args, **kwargs: "合成证据")
    manager = tasks.TaskManager(chat_client_factory=lambda endpoint, page:
        LlmClient(endpoint, page=page, transport=httpx.MockTransport(respond)))

    async def run():
        snapshot = manager.create("console_chat", {"query": query})
        events = [event async for event in manager.stream_events(snapshot.task_id)]
        return manager.get(snapshot.task_id), events

    snapshot, events = asyncio.run(run())
    assert snapshot.status == "completed"
    assert len(requests) == 2  # 无额外模式规划、能力嗅探或重复生成。
    classifier, answer = requests
    assert classifier["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in classifier
    assert classifier["max_tokens"] == 2048
    assert answer["max_tokens"] == 24576  # 用户已提高的上限保持。
    assert answer["thinking"] == {"type": "disabled" if expected == "lookup" else "enabled"}
    assert answer.get("reasoning_effort") == ("low" if expected == "analysis" else None)
    assert [event.event for event in events] == (["token", "done"] if expected == "lookup" else ["thinking", "token", "done"])
    assert session_store.load_messages(profile)[-1]["content"] == "合成正文"
    assert config.get_config_path().read_bytes() == before


def test_unknown_endpoint_keeps_compatible_payload_without_vendor_fields(data_dir, client):
    config.create_profile("代理兼容")
    config.set_active_profile("代理兼容")
    config.patch_config(config.AppConfigPatch.model_validate({"llm": {"global": {
        "baseUrl": "https://proxy.example.com/v1", "apiKey": "fake",
        "model": "custom-model", "reasoningModel": False}}}))
    settings = config.load_config()
    settings.llm.global_.reasoning_model = False
    config.save_config(settings)
    seen = []

    class Fake:
        async def chat(self, messages, **kwargs):
            from app.core.llm import ChatResult
            seen.append(kwargs)
            return ChatResult(content='{"intent":"fallback","answerMode":"lookup"}',
                              finish_reason="stop", usage=None, model="fake")
        async def chat_stream(self, messages, **kwargs):
            from app.core.llm import LlmStreamEvent
            seen.append(kwargs)
            yield LlmStreamEvent.token(1, "合成正文")
            yield LlmStreamEvent.done(2, "stop", None)

    manager = tasks.TaskManager(chat_client_factory=lambda *_: Fake())
    async def run():
        snapshot = manager.create("console_chat", {"query": "你好"})
        return [event async for event in manager.stream_events(snapshot.task_id)]
    assert asyncio.run(run())[-1].event == "done"
    assert seen[0].get("extra_payload") is None
    assert seen[1].get("extra_payload") is None
