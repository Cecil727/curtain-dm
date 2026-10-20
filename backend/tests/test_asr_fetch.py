"""构建期 fetch 幂等与下载分支 mock；不获取真实模型。"""
import importlib.util
from pathlib import Path
from unittest.mock import Mock

import pytest

SPEC = importlib.util.spec_from_file_location("fetch_asr_model", Path(__file__).resolve().parents[1] / "scripts/fetch_asr_model.py")
fetch = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fetch)


def populate(dest, size="small"):
    cache = dest / f"models--Systran--faster-whisper-{size}"
    snapshot = cache / "snapshots" / ("a" * 40)
    snapshot.mkdir(parents=True, exist_ok=True)
    for name in fetch.REQUIRED_FILES:
        (snapshot / name).write_bytes(b"asset")
    (cache / "refs").mkdir(exist_ok=True)
    (cache / "refs/main").write_text(snapshot.name, encoding="utf-8")
    return snapshot


def test_fetch_existing_skip(tmp_path, monkeypatch, capsys):
    import huggingface_hub
    populate(tmp_path)
    download = Mock(side_effect=AssertionError("must skip download"))
    monkeypatch.setattr(huggingface_hub, "snapshot_download", download)
    assert fetch.main(["--dest", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    assert "SKIP already present" in output and output.count("ASSET ") == 4
    assert "bytes=20" in output
    download.assert_not_called()


@pytest.mark.parametrize("size", ["small", "base"])
def test_download_branch_mock_only(tmp_path, monkeypatch, size):
    import huggingface_hub
    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    monkeypatch.setenv("HF_HUB_DISABLE_XET", "0")
    def fake_download(**kwargs):
        assert kwargs == {"repo_id": f"Systran/faster-whisper-{size}", "cache_dir": str(tmp_path),
                          "endpoint": "https://hf-mirror.com", "allow_patterns": list(fetch.REQUIRED_FILES)}
        import os
        assert os.environ["HF_HUB_DISABLE_XET"] == "1"
        return str(populate(tmp_path, size))
    mock = Mock(side_effect=fake_download)
    monkeypatch.setattr(huggingface_hub, "snapshot_download", mock)
    assert fetch.main(["--dest", str(tmp_path), "--model-size", size]) == 0
    mock.assert_called_once()


def test_fetch_endpoint_override(tmp_path, monkeypatch):
    import huggingface_hub
    monkeypatch.setenv("HF_ENDPOINT", "https://example.invalid")
    def fake(**kwargs):
        assert kwargs["endpoint"] == "https://example.invalid"
        return str(populate(tmp_path))
    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake)
    assert fetch.main(["--dest", str(tmp_path)]) == 0


def test_fetch_network_error_no_retry(tmp_path, monkeypatch, capsys):
    import huggingface_hub
    mock = Mock(side_effect=RuntimeError("upstream failure"))
    monkeypatch.setattr(huggingface_hub, "snapshot_download", mock)
    assert fetch.main(["--dest", str(tmp_path)]) == 1
    assert "ERROR model fetch failed" in capsys.readouterr().err
    mock.assert_called_once()


def test_fetch_incomplete_result_is_failure(tmp_path, monkeypatch):
    import huggingface_hub
    monkeypatch.setattr(huggingface_hub, "snapshot_download", Mock(return_value=str(tmp_path)))
    assert fetch.main(["--dest", str(tmp_path)]) == 1


def test_fetch_zero_byte_is_incomplete(tmp_path):
    snapshot = populate(tmp_path)
    (snapshot / "model.bin").write_bytes(b"")
    assert fetch.ready_snapshot(tmp_path, "small") is None


def test_fetch_real_existing_idempotent(monkeypatch, capsys):
    import huggingface_hub
    try:
        snapshot = fetch.ready_snapshot(fetch.DEFAULT_DEST, "small")
        if snapshot is None:
            pytest.skip("本地模型缺失；禁止测试触发下载")
        for name in fetch.REQUIRED_FILES:
            with (snapshot / name).open("rb") as handle:
                handle.read(1)
    except PermissionError:
        pytest.skip("预置模型 ACL 不可读；L1 沙盒外复跑幂等腿")
    mock = Mock(side_effect=AssertionError("real download forbidden"))
    monkeypatch.setattr(huggingface_hub, "snapshot_download", mock)
    assert fetch.main([]) == 0
    assert "SKIP already present" in capsys.readouterr().out
    mock.assert_not_called()