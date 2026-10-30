"""ASR JSON API 校验、错误映射、线程隔离与生成契约。"""
import base64
from threading import get_ident
from unittest.mock import Mock

import pytest

from app.api.modules import asr
from app.core.asr import AsrError, TranscriptionResult
from app.core.asr.engine import MAX_BASE64_LENGTH
from test_asr_engine import wav_bytes

PAYLOAD = {"audioBase64": base64.b64encode(wav_bytes()).decode("ascii"), "mimeType": "audio/wav"}


@pytest.mark.parametrize("payload", [
    {}, {"audioBase64": "%%%", "mimeType": "audio/wav"},
    {"audioBase64": "中", "mimeType": "audio/wav"},
    {"audioBase64": "", "mimeType": "audio/wav"},
    {"audioBase64": "YQ", "mimeType": "audio/wav"},
    dict(PAYLOAD, mimeType="text/plain"), dict(PAYLOAD, mimeType="application/octet-stream"),
    dict(PAYLOAD, mimeType=123), dict(PAYLOAD, extra=True),
    {"audioBase64": 123, "mimeType": "audio/wav"},
    {"audioBase64": "A" * (MAX_BASE64_LENGTH + 1), "mimeType": "audio/wav"},
], ids=["missing", "bad-base64", "unicode", "empty", "padding", "text-mime", "binary-mime", "mime-type", "extra", "base64-type", "oversize"])
def test_invalid_request_422_before_inference(client, monkeypatch, payload):
    invoke = Mock(side_effect=AssertionError("invalid input must not transcribe"))
    monkeypatch.setattr(asr, "transcribe_clip", invoke)
    response = client.post("/api/asr/transcribe", json=payload)
    assert response.status_code == 422
    assert set(response.json()) == {"errorCode", "message"}
    assert response.json()["errorCode"] == "ASR_INVALID"
    invoke.assert_not_called()


@pytest.mark.parametrize("code,status", [
    ("ASR_INVALID", 422), ("ASR_MODEL_NOT_FOUND", 500),
    ("ASR_MODEL_UNAVAILABLE", 500), ("ASR_TRANSCRIPTION_FAILED", 500),
])
def test_error_mapping(client, monkeypatch, code, status):
    monkeypatch.setattr(asr, "transcribe_clip", Mock(side_effect=AsrError(code, "中文说明")))
    response = client.post("/api/asr/transcribe", json=PAYLOAD)
    assert response.status_code == status
    assert response.json() == {"errorCode": code, "message": "中文说明"}


def test_decodable_base64_with_bad_audio(client):
    response = client.post("/api/asr/transcribe", json=dict(PAYLOAD, audioBase64="YWJj"))
    assert response.status_code == 422 and response.json()["errorCode"] == "ASR_INVALID"


def test_duration_limit_422(client):
    payload = dict(PAYLOAD, audioBase64=base64.b64encode(wav_bytes(60.01)).decode("ascii"))
    response = client.post("/api/asr/transcribe", json=payload)
    assert response.status_code == 422 and response.json()["errorCode"] == "ASR_INVALID"


def test_success_camelcase_and_to_thread(client, monkeypatch):
    threads = []
    original = asr.asyncio.to_thread
    async def dispatch(func, *args):
        threads.append(get_ident())
        return await original(func, *args)
    def invoke(audio):
        assert audio == wav_bytes() and get_ident() != threads[0]
        return TranscriptionResult("冒险者遇见绿龙", "zh", 1.0, 100, 3)
    monkeypatch.setattr(asr.asyncio, "to_thread", dispatch)
    monkeypatch.setattr(asr, "transcribe_clip", invoke)
    response = client.post("/api/asr/transcribe", json=dict(PAYLOAD, mimeType="audio/webm;codecs=opus"))
    assert response.status_code == 200
    assert response.json() == {"text": "冒险者遇见绿龙", "language": "zh", "languageProbability": 1.0,
                               "durationMs": 100, "elapsedMs": 3, "words": [], "hasSpeech": True, "speechEndMs": 0}
    assert len(threads) == 1


def test_generated_asr_contract():
    from app.main import app
    schemas = app.openapi()["components"]["schemas"]
    request = schemas["AsrTranscribeRequest"]
    assert request["additionalProperties"] is False
    assert set(request["properties"]) == {"audioBase64", "mimeType", "vocabulary", "wordTimestamps", "detectOnly", "language"}
    assert request["properties"]["audioBase64"]["maxLength"] == MAX_BASE64_LENGTH
    assert set(schemas["AsrTranscribeResponse"]["properties"]) == {
        "text", "language", "languageProbability", "durationMs", "elapsedMs", "words", "hasSpeech", "speechEndMs"}
    responses = app.openapi()["paths"]["/api/asr/transcribe"]["post"]["responses"]
    assert set(responses) == {"200", "422", "500"}
    assert responses["422"]["content"]["application/json"]["schema"]["$ref"].endswith("ApiErrorResponse")