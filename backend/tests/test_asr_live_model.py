"""真模型进程内离线验收；无服务、无下载，缺模型/ACL 才允许 skip。"""
import base64
from pathlib import Path
import socket

import pytest

from app.core.asr import engine

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def real_audio(monkeypatch):
    monkeypatch.setenv("CURTAIN_RESOURCES_DIR", str(ROOT / "resources"))
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setattr(engine, "_model", None)
    try:
        path = engine.resolve_model_path()
        for name in engine.MODEL_FILES:
            with (path / name).open("rb") as handle:
                handle.read(1)
        return (ROOT / ".cache/inputs/asr-test-zh.wav").read_bytes()
    except FileNotFoundError:
        pytest.skip("预置测试 wav 缺失；L1 补件后复跑")
    except PermissionError:
        pytest.skip("监督方模型/wav ACL 拒绝读取；L1 沙盒外复跑")
    except engine.AsrError as exc:
        if exc.code == "ASR_MODEL_NOT_FOUND" or isinstance(exc.__cause__, PermissionError):
            pytest.skip(f"模型缺失或不可读：{exc.code}；L1 沙盒外复跑")
        raise


def deny_network(*args, **kwargs):
    raise AssertionError("ASR runtime attempted network access")


def test_real_model_offline_transcribe(real_audio, monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", deny_network)
    monkeypatch.setattr(socket, "create_connection", deny_network)
    result = engine.transcribe_clip(real_audio)
    assert "冒险者" in result.text or "绿龙" in result.text
    assert result.language == "zh" and result.elapsed_ms > 0
    assert 22000 < result.duration_ms < 23000
    assert result.language_probability > 0


def test_real_model_offline_api(real_audio, client, monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", deny_network)
    monkeypatch.setattr(socket, "create_connection", deny_network)
    response = client.post("/api/asr/transcribe", json={
        "audioBase64": base64.b64encode(real_audio).decode("ascii"), "mimeType": "audio/wav"})
    assert response.status_code == 200
    body = response.json()
    assert "冒险者" in body["text"] or "绿龙" in body["text"]
    assert body["language"] == "zh" and body["elapsedMs"] > 0