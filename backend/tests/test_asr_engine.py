"""离线引擎、时长边界、单例竞态与生成器异常回归。"""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock
import wave

import numpy as np
import pytest

from app.core.asr import engine


def wav_bytes(seconds=0.1):
    out = BytesIO()
    with wave.open(out, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\0\0" * round(seconds * 16000))
    return out.getvalue()


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("CURTAIN_RESOURCES_DIR", str(tmp_path))
    path = tmp_path / "asr-models" / engine.MODEL_CACHE_NAME / "snapshots" / ("a" * 40)
    path.mkdir(parents=True)
    for name in engine.MODEL_FILES:
        (path / name).write_bytes(b"fixture")
    return path


@pytest.fixture(autouse=True)
def isolate_singleton(monkeypatch):
    monkeypatch.setattr(engine, "_model", None)
    monkeypatch.setattr(engine, "_speech_spans", lambda audio: [{"start": 0, "end": audio.size}])


def test_model_path_uses_resources(snapshot):
    assert engine.resolve_model_path() == snapshot


def test_model_path_ref_selects_revision(snapshot):
    cache = snapshot.parent.parent
    (cache / "refs").mkdir()
    (cache / "refs/main").write_text(snapshot.name, encoding="utf-8")
    assert engine.resolve_model_path() == snapshot


@pytest.mark.parametrize("ref", ["../escape", "", "b" * 40])
def test_missing_ref_does_not_choose_unrelated_snapshot(snapshot, ref):
    cache = snapshot.parent.parent
    (cache / "refs").mkdir()
    (cache / "refs/main").write_text(ref, encoding="utf-8")
    with pytest.raises(engine.AsrError) as caught:
        engine.resolve_model_path()
    assert caught.value.code == "ASR_MODEL_NOT_FOUND"


@pytest.mark.parametrize("missing", engine.MODEL_FILES)
def test_incomplete_model_explicit_error(snapshot, missing):
    (snapshot / missing).unlink()
    with pytest.raises(engine.AsrError, match="缺失") as caught:
        engine.resolve_model_path()
    assert caught.value.code == "ASR_MODEL_NOT_FOUND"


def test_missing_model_no_mkdir(tmp_path, monkeypatch):
    absent = tmp_path / "absent"
    monkeypatch.setenv("CURTAIN_RESOURCES_DIR", str(absent))
    with pytest.raises(engine.AsrError) as caught:
        engine.resolve_model_path()
    assert caught.value.code == "ASR_MODEL_NOT_FOUND" and not absent.exists()


def test_model_permission_error(snapshot, monkeypatch):
    from pathlib import Path
    monkeypatch.setattr(Path, "is_file", Mock(side_effect=PermissionError("denied")))
    with pytest.raises(engine.AsrError) as caught:
        engine.resolve_model_path()
    assert caught.value.code == "ASR_MODEL_UNAVAILABLE"


def test_singleton_threads_load_once(snapshot, monkeypatch):
    loaded = object()
    factory = Mock(return_value=loaded)
    monkeypatch.setattr(engine, "_load_model", factory)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert all(value is loaded for value in pool.map(lambda _: engine._get_model(), range(12)))
    factory.assert_called_once_with(snapshot)


def test_loader_cpu_int8_local_only(snapshot, monkeypatch):
    import faster_whisper
    constructor = Mock()
    monkeypatch.setattr(faster_whisper, "WhisperModel", constructor)
    engine._load_model(snapshot)
    constructor.assert_called_once_with(str(snapshot), device="cpu", compute_type="int8", local_files_only=True)


def test_loading_failure_retry_not_cached(snapshot, monkeypatch):
    factory = Mock(side_effect=[RuntimeError("bad model"), object()])
    monkeypatch.setattr(engine, "_load_model", factory)
    with pytest.raises(engine.AsrError) as caught:
        engine._get_model()
    assert caught.value.code == "ASR_MODEL_UNAVAILABLE" and engine._model is None
    assert engine._get_model() is not None and factory.call_count == 2


@pytest.mark.parametrize("audio", [b"", None, "text", b"x" * (engine.MAX_AUDIO_BYTES + 1)], ids=["empty", "none", "wrong-type", "oversize"])
def test_input_bytes_bound(audio):
    with pytest.raises(engine.AsrError) as caught:
        engine.transcribe_clip(audio)
    assert caught.value.code == "ASR_INVALID"


@pytest.mark.parametrize("audio", [b"invalid", b"RIFF0000WAVE", wav_bytes(0)])
def test_corrupt_empty_audio(audio):
    with pytest.raises(engine.AsrError) as caught:
        engine.transcribe_clip(audio)
    assert caught.value.code == "ASR_INVALID" and engine._model is None


def test_decode_duration_exact_boundary():
    assert engine._decode_clip(wav_bytes(60)).size == 960000


def test_over_duration_rejected_before_model(monkeypatch):
    load = Mock(side_effect=AssertionError("must not load"))
    monkeypatch.setattr(engine, "_get_model", load)
    with pytest.raises(engine.AsrError, match="60 秒") as caught:
        engine.transcribe_clip(wav_bytes(60.01))
    assert caught.value.code == "ASR_INVALID"
    load.assert_not_called()


def test_transcribe_result_and_lazy_segments(monkeypatch):
    model = Mock()
    model.transcribe.return_value = (iter([SimpleNamespace(text=" 冒险者"), SimpleNamespace(text="遇见绿龙。 ")]),
                                    SimpleNamespace(language="zh", language_probability=0.99))
    monkeypatch.setattr(engine, "_get_model", lambda: model)
    result = engine.transcribe_clip(wav_bytes(0.2))
    assert result.text == "冒险者遇见绿龙。" and result.language == "zh"
    assert result.language_probability == 0.99 and result.duration_ms == 200 and result.elapsed_ms > 0
    options = model.transcribe.call_args.kwargs
    assert options["beam_size"] == 5 and options["vad_filter"] is True
    assert options["word_timestamps"] is False and "帷幕" in options["initial_prompt"]


def test_generator_failure_classified(monkeypatch):
    def broken():
        yield SimpleNamespace(text="partial")
        raise RuntimeError("decoder failure")
    model = Mock()
    model.transcribe.return_value = (broken(), SimpleNamespace(language="zh", language_probability=1))
    monkeypatch.setattr(engine, "_get_model", lambda: model)
    with pytest.raises(engine.AsrError) as caught:
        engine.transcribe_clip(wav_bytes())
    assert caught.value.code == "ASR_TRANSCRIPTION_FAILED"


def test_inference_serializes_through_generator(monkeypatch):
    from threading import Event
    entered, release = Event(), Event()
    calls = []
    def transcribe(*args, **kwargs):
        calls.append(1)
        def segments():
            entered.set()
            assert release.wait(timeout=5)
            yield SimpleNamespace(text="绿龙")
        return segments(), SimpleNamespace(language="zh", language_probability=1)
    monkeypatch.setattr(engine, "_decode_clip", lambda _: np.zeros(16000))
    monkeypatch.setattr(engine, "_get_model", lambda: SimpleNamespace(transcribe=transcribe))
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(engine.transcribe_clip, b"a")
        try:
            assert entered.wait(timeout=5)
            assert not engine._inference_lock.acquire(blocking=False)
            second = pool.submit(engine.transcribe_clip, b"b")
            assert len(calls) == 1
        finally:
            release.set()
        assert first.result(timeout=5).text == second.result(timeout=5).text == "绿龙"
    assert len(calls) == 2


def test_playlist_external_reference_rejected(monkeypatch):
    # 本地不存在路径，不含外网地址；格式白名单应在解码/模型之前拒绝。
    playlist = b"#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\nfile:///curtain-asr-missing-segment.ts\n#EXT-X-ENDLIST\n"
    load = Mock(side_effect=AssertionError("playlist must not reach inference"))
    monkeypatch.setattr(engine, "_get_model", load)
    with pytest.raises(engine.AsrError) as caught:
        engine.transcribe_clip(playlist)
    assert caught.value.code == "ASR_INVALID"
    load.assert_not_called()
