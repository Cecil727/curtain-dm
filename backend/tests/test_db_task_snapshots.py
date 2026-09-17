"""任务终局快照落盘与 API db 回退测试（排期 D2-R4 拍板口径）。"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.api.modules.tasks as tasks_api_module
from app.core import tasks as tasks_core
from app.db.migrations import initialize_business_db
from app.db.tasks_store import TaskRecord, load_task_record, save_task_record
from app.main import app

pytestmark = pytest.mark.usefixtures("data_dir")


@pytest.fixture(autouse=True)
def initialized_business_db(data_dir: object) -> None:
    """直接使用 TaskManager 的测试也先执行与 lifespan 相同的幂等迁移。"""
    initialize_business_db()


@pytest.fixture()
def make_manager(
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[..., tasks_core.TaskManager]:
    """把 api 模块的 ``_manager()`` 接缝换成当前测试的独立管理器。"""

    def _factory(**kwargs: object) -> tasks_core.TaskManager:
        instance = tasks_core.TaskManager(**kwargs)  # type: ignore[arg-type]
        monkeypatch.setattr(tasks_api_module, "_manager", lambda: instance)
        return instance

    return _factory


async def _run_demo_to_terminal(
    manager: tasks_core.TaskManager,
    *,
    duration_ms: int = 100,
    interval_ms: int = 50,
) -> tasks_core.TaskSnapshot:
    """在当前事件循环里创建 demo_progress 并消费到终局。"""
    snapshot = manager.create(
        "demo_progress",
        {"durationMs": duration_ms, "intervalMs": interval_ms},
    )
    async for _event in manager.stream_events(snapshot.task_id):
        pass
    return manager.get(snapshot.task_id)


def test_demo_terminal_snapshot_is_persisted_with_matching_fields() -> None:
    """demo_progress 终局 → tasks 表一行，字段与内存快照一致、error_code 为空。"""
    manager = tasks_core.TaskManager()
    final = asyncio.run(_run_demo_to_terminal(manager))

    record = load_task_record(final.task_id)
    assert record is not None
    assert record.task_id == final.task_id
    assert record.kind == final.kind == "demo_progress"
    assert record.status == final.status == "completed"
    assert record.created_at == final.created_at
    assert record.finished_at == final.finished_at
    assert record.error_code is None


def test_failed_terminal_snapshot_keeps_error_code() -> None:
    """失败任务终局 → 审计表 status=failed 且保留流内 errorCode。"""

    async def scenario() -> tasks_core.TaskSnapshot:
        manager = tasks_core.TaskManager()
        snapshot = manager.create(
            "chat", {"messages": [{"role": "user", "content": "hi"}]}
        )
        async for _event in manager.stream_events(snapshot.task_id):
            pass
        return manager.get(snapshot.task_id)

    final = asyncio.run(scenario())
    record = load_task_record(final.task_id)
    assert record is not None
    assert record.status == "failed"
    assert record.error_code == "LLM_NOT_CONFIGURED"


def test_cancelled_terminal_snapshot_is_persisted() -> None:
    """取消任务 → 审计表 status=cancelled。"""

    async def scenario() -> tasks_core.TaskSnapshot:
        manager = tasks_core.TaskManager()
        snapshot = manager.create(
            "demo_progress", {"durationMs": 60_000, "intervalMs": 200}
        )
        await manager.wait_for_events(snapshot.task_id, timeout=1)
        return await manager.cancel(snapshot.task_id)

    final = asyncio.run(scenario())
    record = load_task_record(final.task_id)
    assert record is not None
    assert record.status == final.status == "cancelled"
    assert record.error_code is None


def test_db_write_failure_does_not_change_terminal_semantics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """审计写库失败只记服务端日志，任务仍正常 completed 且有 finished_at。"""

    def broken_save(_record: TaskRecord) -> None:
        raise RuntimeError("simulated audit database failure")

    monkeypatch.setattr(tasks_core, "save_task_record", broken_save)
    manager = tasks_core.TaskManager()
    final = asyncio.run(_run_demo_to_terminal(manager))

    assert final.status == "completed"
    assert final.finished_at is not None
    assert load_task_record(final.task_id) is None


def test_db_only_terminal_snapshot_is_visible_on_get_and_hidden_from_memory_endpoints(
    client: TestClient,
    make_manager: Callable[..., tasks_core.TaskManager],
) -> None:
    """仅存 db 的终局快照：GET 200 回退命中；events / cancel 维持内存语义 404。"""
    make_manager()
    task_id = "c" * 32
    save_task_record(
        TaskRecord(
            task_id=task_id,
            kind="demo_progress",
            status="completed",
            created_at="2026-09-18T00:00:00+00:00",
            finished_at="2026-09-18T00:00:01+00:00",
            error_code=None,
        )
    )

    response = client.get(f"/api/tasks/{task_id}")
    assert response.status_code == 200
    assert response.json() == {
        "taskId": task_id,
        "kind": "demo_progress",
        "status": "completed",
        "createdAt": "2026-09-18T00:00:00+00:00",
        "finishedAt": "2026-09-18T00:00:01+00:00",
    }
    assert client.get(f"/api/tasks/{task_id}/events").status_code == 404
    assert client.post(f"/api/tasks/{task_id}/cancel").status_code == 404


def test_evicted_memory_task_get_falls_back_to_audit_database(
    client: TestClient,
    make_manager: Callable[..., tasks_core.TaskManager],
) -> None:
    """内存 FIFO 逐出后，单查仍从 business.db 返回终局快照。"""
    manager = make_manager(max_tasks=1)

    async def scenario() -> tuple[str, str]:
        first = await _run_demo_to_terminal(manager)
        second = await _run_demo_to_terminal(manager)
        assert first.task_id not in manager.task_ids()
        return first.task_id, second.task_id

    evicted_id, retained_id = asyncio.run(scenario())
    response = client.get(f"/api/tasks/{evicted_id}")
    assert response.status_code == 200
    assert response.json()["taskId"] == evicted_id
    assert response.json()["status"] == "completed"
    assert client.get(f"/api/tasks/{retained_id}").status_code == 200


def test_get_openapi_documents_database_fallback(
    client: TestClient,
) -> None:
    """OpenAPI 单查描述明确包含「逐出 / 重启后 db 回退」说明。"""
    operation: dict[str, Any] = app.openapi()["paths"]["/api/tasks/{task_id}"]["get"]
    assert "业务库" in operation["description"]
    assert "重启" in operation["responses"]["404"]["description"]
    assert tasks_api_module.ERROR_CODE_TASK_NOT_FOUND == "TASK_NOT_FOUND"
