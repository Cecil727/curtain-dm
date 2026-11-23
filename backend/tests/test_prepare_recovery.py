from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.modules import prepare as prepare_api
from app.core import config, task_recovery, tasks
from app.core.ingest import pipeline
from app.core.rag import store
from app.db import db_connect

PROFILE = "恢复验收"


@pytest.fixture
def prepared(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config.create_profile(PROFILE)
    config.set_active_profile(PROFILE)
    monkeypatch.setattr(tasks, "_MANAGER", tasks.TaskManager())
    monkeypatch.setattr(store, "embed_documents", lambda texts: [[0.0] * 512 for _ in texts])


def _result(client: TestClient, task_id: str) -> dict:
    response = client.get(f"/api/tasks/{task_id}/events")
    assert response.status_code == 200
    return json.loads([line[6:] for line in response.text.splitlines() if line.startswith("data: ")][-1])


def _docs(profile: str = PROFILE) -> list[tuple]:
    with db_connect("module_kb", profile=profile) as conn:
        return [tuple(row) for row in conn.execute(
            "SELECT doc_id, json_extract(meta, '$.source_file') FROM documents ORDER BY 2"
        )]


def test_checkpoint_read_closes_file_before_atomic_replace(
    prepared: None, monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = uuid4().hex
    checkpoint = task_recovery.TaskCheckpoint(id=key, task_id=key, kind="module_ingest", label="旧快照")
    task_recovery.save(PROFILE, checkpoint)
    original_write = task_recovery.atomic_write_text
    read_open = threading.Event()
    release = threading.Event()
    writer_started = threading.Event()
    replace_started = threading.Event()

    def paused_read(path, *, encoding):
        with path.open(encoding=encoding) as source:
            read_open.set()
            assert release.wait(5)
            return source.read()

    def observed_write(path, content):
        replace_started.set()
        original_write(path, content)

    def save_updated():
        writer_started.set()
        task_recovery.save(PROFILE, checkpoint.model_copy(update={"label": "新快照"}))

    with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=2) as pool:
        patch.setattr(Path, "read_text", paused_read)
        patch.setattr(task_recovery, "atomic_write_text", observed_write)
        read = pool.submit(task_recovery.read, PROFILE, key)
        try:
            assert read_open.wait(5)
            write = pool.submit(save_updated)
            assert writer_started.wait(5)
            assert not replace_started.wait(0.1)
        finally:
            release.set()
        assert read.result(timeout=5).label == "旧快照"
        write.result(timeout=5)
    assert task_recovery.read(PROFILE, key).label == "新快照"


def test_cancel_waits_for_file_and_resume_keeps_completed_work(
    client: TestClient, prepared: None, data_dir: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = data_dir / "sources"
    source.mkdir()
    for name in ("第一卷.txt", "第二卷.txt"):
        (source / name).write_text(f"{name} 风灯村守卫经过北门。", encoding="utf-8")
    entered = threading.Event()
    release = threading.Event()

    def blocked(texts):
        entered.set()
        assert release.wait(5)
        return [[0.0] * 512 for _ in texts]

    monkeypatch.setattr(store, "embed_documents", blocked)
    task = client.post("/api/tasks", json={
        "kind": "module_ingest", "params": {"filePaths": [str(source)], "moduleName": "双文件"}
    }).json()["taskId"]
    try:
        assert entered.wait(5)
        assert client.post(f"/api/tasks/{task}/cancel").json()["status"] == "running"
        assert client.post(f"/api/tasks/{task}/cancel").json()["status"] == "running"
        assert client.delete(f"/api/system/profiles/{PROFILE}").json()["errorCode"] == "PROFILE_BUSY"
        blocked_upload = client.post("/api/modules/upload", json={"fileName": "并行.txt", "contentBase64": "eA=="})
        assert blocked_upload.status_code == 409
        assert blocked_upload.json()["errorCode"] == "PROFILE_BUSY"
    finally:
        release.set()

    cancelled = _result(client, task)
    assert cancelled["finishReason"] == "aborted"
    assert cancelled["result"]["ingested"] == cancelled["result"]["pending"] == 1
    assert client.get(f"/api/tasks/{task}").json()["status"] == "cancelled"
    first = _docs()
    assert len(first) == 1
    monkeypatch.setattr(tasks, "_MANAGER", tasks.TaskManager())
    [checkpoint] = client.get("/api/modules/recovery").json()
    assert checkpoint["status"] == "resumable"
    assert checkpoint["completedFiles"] == 1 and checkpoint["totalFiles"] == 2
    resumed = client.post(f"/api/modules/recovery/{checkpoint['id']}/resume")
    assert resumed.status_code == 200
    assert _result(client, resumed.json()["taskId"])["result"]["pending"] == 0
    assert _docs()[0] == first[0] and len(_docs()) == 2
    assert client.get("/api/modules/recovery").json() == []
    assert client.delete(f"/api/system/profiles/{PROFILE}").status_code == 200


@pytest.mark.parametrize("already_archived", [False, True])
def test_resume_after_index_before_checkpoint_without_duplicate(
    client: TestClient, prepared: None, monkeypatch: pytest.MonkeyPatch, already_archived: bool,
) -> None:
    original_archive = pipeline._archive_source
    original_save = task_recovery.save

    def interrupted_archive(*_args):
        raise RuntimeError("测试中断于索引完成之后")

    def interrupted_save(profile, checkpoint):
        if checkpoint.outcomes:
            raise OSError("测试中断于归档完成之后")
        return original_save(profile, checkpoint)

    if already_archived:
        monkeypatch.setattr(task_recovery, "save", interrupted_save)
    else:
        monkeypatch.setattr(pipeline, "_archive_source", interrupted_archive)
    uploaded = client.post("/api/modules/upload", json={
        "fileName": "路径恢复.txt", "contentBase64": "YXJjaGl2ZSBwcm9iZQ==", "moduleName": "恢复模组",
    })
    assert uploaded.status_code == 200
    assert _result(client, uploaded.json()["taskId"])["errorCode"] == tasks.ERROR_CODE_TASK_INTERNAL
    before = _docs()
    assert len(before) == 1
    assert bool(list(config.resolve_profile_path(PROFILE, "inbox").glob("*.txt"))) is not already_archived
    monkeypatch.setattr(pipeline, "_archive_source", original_archive)
    monkeypatch.setattr(task_recovery, "save", original_save)
    monkeypatch.setattr(tasks, "_MANAGER", tasks.TaskManager())
    [checkpoint] = client.get("/api/modules/recovery").json()
    assert checkpoint["completedFiles"] == 0
    resumed = client.post(f"/api/modules/recovery/{checkpoint['id']}/resume")
    assert resumed.status_code == 200
    assert _result(client, resumed.json()["taskId"])["result"]["skipped"] == 1
    assert _docs() == before
    [file] = client.get("/api/modules/files").json()["files"]
    assert file["stage"] == "archived"
    assert client.get("/api/modules/recovery").json() == []


def test_upload_remains_bound_to_original_profile_during_disk_write(
    client: TestClient, prepared: None, monkeypatch: pytest.MonkeyPatch,
) -> None:
    config.create_profile("另一份档案")
    stale = client.post("/api/modules/upload", json={
        "fileName": "旧请求.txt", "contentBase64": "eA==", "expectedProfile": "另一份档案",
    })
    assert stale.status_code == 409 and stale.json()["errorCode"] == "PROFILE_CHANGED"
    assert client.get("/api/modules/files").json()["files"] == []
    entered = threading.Event()
    release = threading.Event()
    original_write = prepare_api.atomic_write_bytes

    def delayed_write(path, data):
        entered.set()
        assert release.wait(5)
        return original_write(path, data)

    monkeypatch.setattr(prepare_api, "atomic_write_bytes", delayed_write)
    with ThreadPoolExecutor() as pool:
        request = pool.submit(client.post, "/api/modules/upload",
                              json={"fileName": "切档.txt", "contentBase64": "dGVzdA=="})
        try:
            assert entered.wait(5)
            assert client.post("/api/system/profiles/active", json={"name": "另一份档案"}).status_code == 200
            assert client.delete(f"/api/system/profiles/{PROFILE}").status_code == 409
        finally:
            release.set()
        uploaded = request.result(timeout=5)
    assert uploaded.status_code == 200
    assert _result(client, uploaded.json()["taskId"])["result"]["ingested"] == 1
    assert len(_docs()) == 1
    assert client.get("/api/modules/files").json()["files"] == []


def test_interrupted_generation_notice_is_profile_scoped_and_dismissible(
    client: TestClient, prepared: None,
) -> None:
    task_id = uuid4().hex
    task_recovery.save(PROFILE, task_recovery.TaskCheckpoint(
        id=task_id, task_id=task_id, kind="npc_memory_points", label="证据样本",
    ))
    assert client.get("/api/modules/recovery").json()[0]["status"] == "retry"
    assert client.post(f"/api/modules/recovery/{task_id}/resume").status_code == 422
    config.create_profile("另一份档案")
    config.set_active_profile("另一份档案")
    assert client.get("/api/modules/recovery").json() == []
    assert client.delete(f"/api/modules/recovery/{task_id}").status_code == 404
    config.set_active_profile(PROFILE)
    assert client.delete(f"/api/modules/recovery/{task_id}").status_code == 204
    assert client.get("/api/modules/recovery").json() == []
