"""D6R1.5 纯预算函数与任务内检测缓存；全部离线替身。"""
import asyncio
from pathlib import Path

import pytest

from app.core import config, tasks
from app.core.llm import LlmError
from app.core.llm.reasoning import REASONING_VENDORS, build_thinking_payload, is_reasoning_message

@pytest.mark.parametrize("base,limit,expected", [
    ("https://api.deepseek.com", 8192, {"thinking": {"type": "enabled"}, "reasoning_effort": "low"}),
    ("https://api.deepseek.com/v1", 9, {"thinking": {"type": "enabled"}, "reasoning_effort": "low"}),
    ("https://API.DEEPSEEK.COM:443/v1", 96, {"thinking": {"type": "enabled"}, "reasoning_effort": "low"}),
    ("https://dashscope.aliyuncs.com/compatible-mode/v1", 9, {"enable_thinking": True, "thinking_budget": 4}),
    ("https://dashscope.aliyuncs.com:8443/v1", 96, {"enable_thinking": True, "thinking_budget": 48}),
    ("https://proxy.example.com/v1", 8192, None),
    ("https://api.deepseek.com.proxy.example.com/v1", 8192, None),
    ("https://api.deepseek.com", None, None),
    ("https://api.deepseek.com", 0, None),
    ("https://api.deepseek.com", 1, None),
    ("https://api.deepseek.com", -1, None),
])
def test_budget(base, limit, expected):
    assert build_thinking_payload(base, limit) == expected
    assert set(REASONING_VENDORS) == {"api.deepseek.com", "dashscope.aliyuncs.com"}

@pytest.mark.parametrize("message,expected", [
    ({}, False), ({"reasoning_content": ""}, False),
    ({"reasoning_content": "  \n "}, False), ({"reasoning_content": None}, False),
    ({"reasoning_content": 1}, False), ({"reasoning_content": " reason "}, True),
    ({"content": "reasoning", "thinking": "yes"}, False),
])
def test_reasoning_signal(message, expected):
    assert is_reasoning_message(message) is expected

@pytest.mark.parametrize("detected", [True, False, "error"])
def test_task_snapshot_detects_at_most_once(data_dir: Path, detected, caplog):
    endpoint = config.LlmEndpointConfig(api_key="fake-" + "credential")
    config.save_config(config.AppConfig(llm=config.LlmConfig(global_=endpoint)))
    class Detector:
        calls = 0
        async def detect_reasoning(self):
            self.calls += 1
            if detected == "error":
                raise LlmError("LLM_NETWORK_ERROR", "offline error")
            return detected
    detector = Detector()
    before = config.get_config_path().read_bytes()
    async def scenario():
        first = await tasks.resolve_generation_extras(endpoint, "prepare", 8192, client=detector)
        second = await tasks.resolve_generation_extras(endpoint, "prepare", 24576, client=detector)
        return first, second
    first, second = asyncio.run(scenario())
    assert detector.calls == 1
    if detected is True:
        assert first == {"thinking": {"type": "enabled"}, "reasoning_effort": "low"}
        assert second == first
    else:
        assert first is second is None
    if detected == "error":
        assert config.get_config_path().read_bytes() == before
        assert config.load_config().llm.global_.reasoning_model is None
        assert "LLM_NETWORK_ERROR" in caplog.text
    else:
        assert config.load_config().llm.global_.reasoning_model is detected

def test_absent_endpoint_does_not_detect():
    assert asyncio.run(tasks.resolve_generation_extras(None, "prepare", 8192)) is None
