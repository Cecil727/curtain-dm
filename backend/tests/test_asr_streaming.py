"""语音门控、术语边界与词时间戳接口回归。"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.api.modules import asr
from app.core.asr import engine
from app.core.asr.vocabulary import build_prompt, normalize_terms
from test_asr_api import PAYLOAD
from test_asr_engine import wav_bytes


def test_real_silence_skips_whisper(monkeypatch):
    load = Mock(side_effect=AssertionError("silence must not load Whisper"))
    monkeypatch.setattr(engine, "_get_model", load)
    result = engine.transcribe_clip(wav_bytes(2), word_timestamps=True)
    assert result.text == "" and not result.has_speech and result.words == ()
    assert result.duration_ms == 2000 and result.speech_end_ms == 0
    load.assert_not_called()


def test_speech_probe_skips_whisper(monkeypatch):
    monkeypatch.setattr(engine, "_speech_spans", lambda _: [{"start": 320, "end": 2400}])
    load = Mock(side_effect=AssertionError("probe must not load Whisper"))
    monkeypatch.setattr(engine, "_get_model", load)
    result = engine.transcribe_clip(wav_bytes(.2), detect_only=True)
    assert result.has_speech and result.speech_end_ms == 150 and result.text == ""
    load.assert_not_called()


def test_prompt_and_word_timestamps(monkeypatch):
    model = SimpleNamespace(transcribe=Mock(return_value=(iter([
        SimpleNamespace(text="艾琳 NPC", words=[SimpleNamespace(word="艾琳", start=.02, end=.1),
                                                  SimpleNamespace(word=" NPC", start=.1, end=.2)])
    ]), SimpleNamespace(language="zh", language_probability=.9))))
    monkeypatch.setattr(engine, "_speech_spans", lambda _: [{"start": 0, "end": 2400}])
    monkeypatch.setattr(engine, "_get_model", lambda: model)
    result = engine.transcribe_clip(wav_bytes(.2), vocabulary=["艾琳"], word_timestamps=True)
    assert [(w.text, w.start_ms, w.end_ms) for w in result.words] == [("艾琳", 20, 100), (" NPC", 100, 200)]
    options = model.transcribe.call_args.kwargs
    assert options["word_timestamps"] and options["vad_filter"] and options["beam_size"] == 5
    assert options["temperature"] == 0.0
    assert "艾琳" in options["initial_prompt"] and "帷幕" in options["initial_prompt"]


def test_vocabulary_bounded_deduplicated_and_token_budget():
    assert normalize_terms([" NPC ", "npc", "ＮＰＣ", "", "x\n", "词" * 33, "艾琳"]) == ["NPC", "艾琳"]
    assert len(normalize_terms([str(i) for i in range(100)])) == 64
    prompt = build_prompt(["角色" + str(i) for i in range(64)], lambda text: len(text) * 2)
    assert len(prompt) * 2 <= 180
    assert "帷幕" in prompt and not prompt.endswith("、")


@pytest.mark.parametrize("options", [
    {"vocabulary": ["x"] * 65}, {"vocabulary": ["x" * 33]}, {"vocabulary": [" "]},
    {"vocabulary": ["x\n"]}, {"vocabulary": [3]}, {"language": "unknown"}, {"wordTimestamps": "true"}, {"detectOnly": 1},
])
def test_invalid_options_do_not_infer(client, monkeypatch, options):
    invoke = Mock()
    monkeypatch.setattr(asr, "transcribe_clip", invoke)
    response = client.post("/api/asr/transcribe", json={**PAYLOAD, **options})
    assert response.status_code == 422 and response.json()["errorCode"] == "ASR_INVALID"
    invoke.assert_not_called()


def test_options_passed_to_worker_and_words_camelcase(client, monkeypatch):
    invoke = Mock(return_value=engine.TranscriptionResult("艾琳", "zh", .9, 200, 1,
                  (engine.TranscriptWord("艾琳", 10, 180),), True, 185))
    monkeypatch.setattr(asr, "transcribe_clip", invoke)
    response = client.post("/api/asr/transcribe", json={**PAYLOAD, "vocabulary": ["艾琳", "艾琳"], "wordTimestamps": True, "language": "zh"})
    assert response.status_code == 200
    assert response.json()["words"] == [{"text": "艾琳", "startMs": 10, "endMs": 180}]
    assert invoke.call_args.kwargs == {"vocabulary": ["艾琳"], "word_timestamps": True, "language": "zh"}


def test_vocabulary_only_names_no_archive_contents(client, monkeypatch):
    monkeypatch.setattr(asr.config_core, "require_active_profile", lambda: "测试档案")
    monkeypatch.setattr(asr.candidates, "read_state", lambda _: {"moduleName": "雾松谷", "items": [{"name": "艾琳", "summary": "秘密正文"}]})
    monkeypatch.setattr(asr.npc_roster, "read_state", lambda _: {"items": [{"name": "艾琳", "card": {"name": "艾伦", "description": "其他秘密"}}]})
    response = client.get("/api/asr/vocabulary")
    assert response.status_code == 200
    data = response.json()
    assert data["profileName"] == "测试档案"
    assert all(t in data["vocabulary"] for t in ["帷幕", "雾松谷", "艾琳", "艾伦"])
    assert data["vocabulary"].count("艾琳") == 1 and "秘密" not in str(data)


def test_no_profile_still_has_product_terms(client, monkeypatch):
    def missing():
        raise asr.config_core.ProfileRequiredError("missing")
    monkeypatch.setattr(asr.config_core, "require_active_profile", missing)
    data = client.get("/api/asr/vocabulary").json()
    assert data["profileName"] is None and "帷幕" in data["vocabulary"]


def test_corrupt_vocabulary_explicit_error(client, monkeypatch):
    monkeypatch.setattr(asr.config_core, "require_active_profile", lambda: "测试档案")
    monkeypatch.setattr(asr.candidates, "read_state", Mock(side_effect=ValueError("private details")))
    response = client.get("/api/asr/vocabulary")
    assert response.status_code == 500
    assert response.json()["errorCode"] == "ASR_CONTEXT_UNAVAILABLE" and "private" not in response.text
