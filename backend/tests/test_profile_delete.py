"""D4R3：``DELETE /api/system/profiles/{name}`` 档案删除（PRD v2.13 / #28）。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.api.modules.system as system_api
from app.core import config as config_core
from app.core import tasks as tasks_core
from app.core.llm import FINISH_REASON_STOP, ChatResult


class _NeverStreamClient:
    """最小替身：分类返回 fallback；正文流不主动产出（用于占用任务）。"""

    async def chat(
        self,
        messages: Sequence[dict[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> ChatResult:
        return ChatResult(
            content='{"intent":"fallback","spellFilter":null}',
            finish_reason=FINISH_REASON_STOP,
            usage=None,
            model="fake",
        )

    async def chat_stream(
        self,
        messages: Sequence[dict[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> AsyncIterator[Any]:
        await asyncio.sleep(60)
        if False:  # pragma: no cover - 让函数保持 async generator 形态
            yield None


def _create(client: TestClient, name: str) -> None:
    response = client.post("/api/system/profiles", json={"name": name})
    assert response.status_code == 200


def test_delete_profile_case_insensitive_and_current_becomes_null(client: TestClient) -> None:
    """大小写不敏感命中规范名；删当前档案后 activeProfile=null（⛔ 不自动改指）。"""
    _create(client, "DeleteMe")
    _create(client, "KeepMe")
    assert client.post("/api/system/profiles/active", json={"name": "DeleteMe"}).status_code == 200

    response = client.delete("/api/system/profiles/deleteme")
    assert response.status_code == 200
    body = response.json()
    assert body["activeProfile"] is None
    assert not (config_core.get_save_dir() / "DeleteMe").exists()
    assert (config_core.get_save_dir() / "KeepMe").is_dir()
    assert [
        (item["name"], item["isActive"]) for item in client.get("/api/system/profiles").json()
    ] == [("KeepMe", False)]
    persisted = json.loads(config_core.get_config_path().read_text(encoding="utf-8"))
    assert persisted["activeProfile"] is None


def test_delete_non_current_profile_keeps_active(client: TestClient) -> None:
    """删除非当前档案不影响 activeProfile。"""
    _create(client, "Active")
    _create(client, "Other")
    client.post("/api/system/profiles/active", json={"name": "Active"})

    response = client.delete("/api/system/profiles/Other")
    assert response.status_code == 200
    assert response.json()["activeProfile"] == "Active"
    assert (config_core.get_save_dir() / "Active").is_dir()
    assert not (config_core.get_save_dir() / "Other").exists()


def test_delete_missing_profile_returns_404_top_level_error(client: TestClient) -> None:
    """不存在 / 非法路径 part 一律 404 ``PROFILE_NOT_FOUND``（顶层错误体）。"""
    missing = client.delete("/api/system/profiles/不存在")
    assert missing.status_code == 404
    assert missing.json()["errorCode"] == "PROFILE_NOT_FOUND"
    assert set(missing.json()) == {"errorCode", "message"}


def test_delete_rejects_path_traversal_without_touching_outside(
    client: TestClient, data_dir: Path
) -> None:
    """防穿越：含分隔符 / ``..`` 的名字按不存在处理，save/ 外文件零触碰。"""
    save_dir = config_core.get_save_dir()
    save_dir.mkdir(parents=True, exist_ok=True)
    victim = data_dir / "victim.txt"
    victim.write_text("must-stay", encoding="utf-8")

    with pytest.raises(config_core.ProfileNotFoundError):
        config_core.delete_profile("../victim")
    with pytest.raises(config_core.ProfileNotFoundError):
        config_core.delete_profile("a/b")

    encoded = client.delete("/api/system/profiles/%2E%2E%2Fvictim")
    assert encoded.status_code == 404
    assert encoded.json()["errorCode"] == "PROFILE_NOT_FOUND"

    assert victim.read_text(encoding="utf-8") == "must-stay"
    assert sorted(path.name for path in save_dir.iterdir()) == []


def test_delete_busy_profile_returns_409(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """有进行中任务的档案 → 409 ``PROFILE_BUSY``，目录保持原样。"""
    _create(client, "Busy")

    class _BusyManager:
        def has_active_task_for_profile(self, profile: str) -> bool:
            assert profile == "Busy"
            return True

    monkeypatch.setattr(system_api.tasks_core, "get_task_manager", lambda: _BusyManager())

    response = client.delete("/api/system/profiles/busy")
    assert response.status_code == 409
    assert response.json()["errorCode"] == "PROFILE_BUSY"
    assert "进行中" in response.json()["message"]
    assert (config_core.get_save_dir() / "Busy").is_dir()


def test_task_manager_busy_scan_uses_console_profile_snapshot(data_dir: Path) -> None:
    """TaskManager 内存扫描：非终局 console_chat 的 params.profile 快照命中目标档案。"""
    config_core.create_profile("扫描档案")
    config_core.set_active_profile("扫描档案")
    manager = tasks_core.TaskManager(chat_client_factory=lambda endpoint, page: _NeverStreamClient())

    async def _scenario() -> None:
        snapshot = manager.create("console_chat", {"query": "占用任务"})
        assert manager.has_active_task_for_profile("扫描档案") is True
        assert manager.has_active_task_for_profile("scan-profile-missing") is False
        await manager.cancel(snapshot.task_id)

    asyncio.run(_scenario())
    assert manager.has_active_task_for_profile("扫描档案") is False
