"""D9R2：内存锁状态机、真实锁竞争、HTTP 契约及在飞 ASR 归属。"""
import asyncio
from dataclasses import FrozenInstanceError
from threading import Event

import httpx
import pytest

from app.api.modules import asr, mic
from app.core.asr import TranscriptionResult
from app.core.mic import MicLock, MicTarget
from app.main import app

CONSOLE = MicTarget("console")
NPC_A = MicTarget("npc", "npc-a")
NPC_B = MicTarget("npc", "npc-b")


@pytest.fixture(autouse=True)
def isolated_mic(monkeypatch):
    monkeypatch.setattr(mic, "mic_lock", MicLock())


@pytest.mark.parametrize("kind,npc_id", [
    ("npc", None), ("npc", ""), ("npc", " \t\n"), ("npc", 1),
    ("console", "npc-a"), ("console", ""), ("other", None),
])
def test_core_invalid_target(kind, npc_id):
    with pytest.raises(ValueError):
        MicTarget(kind, npc_id)


@pytest.mark.parametrize("first,second", [
    (CONSOLE, NPC_A), (NPC_A, CONSOLE), (NPC_A, NPC_B),
])
def test_preempt_refresh_and_late_release(first, second):
    async def scenario():
        lock = MicLock()
        assert (await lock.status()).holder is None
        assert (await lock.status()).revision == 0
        acquired = await lock.acquire(first)
        assert (acquired.holder, acquired.revision, acquired.evicted) == (first, 1, None)
        refreshed = await lock.acquire(MicTarget(first.kind, first.npc_id))
        assert (refreshed.holder, refreshed.revision, refreshed.evicted) == (first, 1, None)
        preempted = await lock.acquire(second)
        assert (preempted.holder, preempted.revision, preempted.evicted) == (second, 2, first)
        late = await lock.release(first)
        assert (late.holder, late.revision) == (second, 2)
        released = await lock.release(second)
        assert (released.holder, released.revision) == (None, 3)
        assert await lock.release(second) == released
        assert (await lock.acquire(first)).revision == 4
        # 响应是不可变快照，后续切换不反向改写旧响应。
        assert acquired.holder == first and acquired.revision == 1
        with pytest.raises(FrozenInstanceError):
            acquired.holder = second
        assert (await MicLock().status()).revision == 0
    asyncio.run(scenario())


def test_empty_release_is_noop():
    async def scenario():
        lock = MicLock()
        for target in (CONSOLE, NPC_A, NPC_B):
            result = await lock.release(target)
            assert result.holder is None and result.revision == 0
    asyncio.run(scenario())


def test_contending_acquires_are_atomic_and_status_waits():
    async def scenario():
        lock = MicLock()
        targets = [MicTarget("npc", f"npc-{i}") for i in range(40)]
        # 主动占住实际 asyncio.Lock，使所有操作进入竞争队列。
        await lock._lock.acquire()
        pending = [asyncio.create_task(lock.acquire(target)) for target in targets]
        reader = asyncio.create_task(lock.status())
        await asyncio.sleep(0)
        assert all(not task.done() for task in [*pending, reader])
        lock._lock.release()
        acquired = await asyncio.wait_for(asyncio.gather(*pending), timeout=2)
        assert [row.revision for row in acquired] == list(range(1, 41))
        assert [row.holder for row in acquired] == targets
        assert [row.evicted for row in acquired] == [None, *targets[:-1]]
        snapshot = await reader
        assert (snapshot.holder, snapshot.revision) == (targets[-1], 40)
        # 被抢占者同时迟到 release，不得清掉最终 holder。
        late = await asyncio.gather(*(lock.release(t) for t in targets[:-1]))
        assert all(row == snapshot for row in late)
        assert await lock.status() == snapshot
    asyncio.run(scenario())


def test_contending_same_target_refresh_and_release_count_once():
    async def scenario():
        lock = MicLock()
        rows = await asyncio.gather(*(lock.acquire(CONSOLE) for _ in range(40)))
        assert all(row.revision == 1 and row.evicted is None for row in rows)
        rows = await asyncio.gather(*(lock.release(CONSOLE) for _ in range(40)))
        assert all(row.holder is None and row.revision == 2 for row in rows)
    asyncio.run(scenario())


def test_api_full_state_chain(client):
    def post(action, target, expected):
        response = client.post("/api/mic/" + action, json=target)
        assert response.status_code == 200
        assert response.json() == expected
        status = client.get("/api/mic/status")
        assert status.status_code == 200
        assert status.json() == {k: v for k, v in expected.items() if k != "evicted"}
    c, a, b = {"kind": "console"}, {"kind": "npc", "npcId": "npc-a"}, {"kind": "npc", "npcId": "npc-b"}
    assert client.get("/api/mic/status").json() == {"holder": None, "revision": 0}
    post("release", c, dict(holder=None, revision=0))
    post("acquire", c, dict(holder=c, revision=1, evicted=None))
    post("acquire", c, dict(holder=c, revision=1, evicted=None))
    post("acquire", a, dict(holder=a, revision=2, evicted=c))
    post("acquire", a, dict(holder=a, revision=2, evicted=None))
    post("release", c, dict(holder=a, revision=2))
    post("acquire", b, dict(holder=b, revision=3, evicted=a))
    post("release", a, dict(holder=b, revision=3))
    post("release", b, dict(holder=None, revision=4))
    post("release", b, dict(holder=None, revision=4))


@pytest.mark.parametrize("action", ["acquire", "release"])
@pytest.mark.parametrize("payload", [
    {"kind": "npc"}, {"kind": "npc", "npcId": ""}, {"kind": "npc", "npcId": " \t\n"},
    {"kind": "console", "npcId": "npc-a"}, {"kind": "console", "npcId": None},
    {"kind": "unknown"}, {}, {"kind": "npc", "npcId": 1},
    {"kind": "npc", "npcId": None}, {"kind": "console", "extra": True},
], ids=["missing-id", "empty-id", "blank-id", "console-id", "console-null-id",
        "unknown-kind", "missing-kind", "numeric-id", "null-id", "extra"])
def test_api_invalid_target_is_top_level_422_and_preserves_state(client, action, payload):
    original = {"kind": "npc", "npcId": "existing"}
    client.post("/api/mic/acquire", json=original)
    response = client.post("/api/mic/" + action, json=payload)
    assert response.status_code == 422
    body = response.json()
    assert set(body) == {"errorCode", "message"}
    assert body["errorCode"] == "MIC_INVALID" and body["message"]
    assert client.get("/api/mic/status").json() == {"holder": original, "revision": 1}


@pytest.mark.parametrize("action", ["acquire", "release"])
def test_malformed_json_is_contract_error(client, action):
    response = client.post("/api/mic/" + action, content="{", headers={"Content-Type": "application/json"})
    assert response.status_code == 422
    assert set(response.json()) == {"errorCode", "message"}
    assert response.json()["errorCode"] == "MIC_INVALID"


def test_inflight_transcription_survives_preemption(monkeypatch):
    started, finish = Event(), Event()
    def transcribe(audio):
        assert audio == b"a"
        started.set()
        assert finish.wait(3), "test must release inference worker"
        return TranscriptionResult("原调用方的转写", "zh", 1.0, 100, 1)
    monkeypatch.setattr(asr, "transcribe_clip", transcribe)
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api:
            await api.post("/api/mic/acquire", json={"kind": "console"})
            pending = asyncio.create_task(api.post("/api/asr/transcribe", json={"audioBase64": "YQ==", "mimeType": "audio/wav"}))
            try:
                assert await asyncio.to_thread(started.wait, 2)
                switched = await api.post("/api/mic/acquire", json={"kind": "npc", "npcId": "npc-a"})
                assert switched.json() == {"holder": {"kind": "npc", "npcId": "npc-a"}, "revision": 2, "evicted": {"kind": "console"}}
                assert not pending.done()
            finally:
                finish.set()
                response = await asyncio.wait_for(pending, 3)
            assert response.status_code == 200 and response.json()["text"] == "原调用方的转写"
            assert (await api.get("/api/mic/status")).json() == {"holder": {"kind": "npc", "npcId": "npc-a"}, "revision": 2}
    asyncio.run(scenario())


def test_generated_mic_contract():
    spec = app.openapi()
    schemas = spec["components"]["schemas"]
    for action, method, model in [("status", "get", "MicStatusResponse"),
                                  ("acquire", "post", "MicAcquireResponse"),
                                  ("release", "post", "MicStatusResponse")]:
        path = spec["paths"]["/api/mic/" + action]
        assert set(path) == {method}
        operation = path[method]
        assert operation["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith(model)
        if method == "post":
            assert operation["requestBody"]["required"] is True
            assert operation["responses"]["422"]["content"]["application/json"]["schema"]["$ref"].endswith("ApiErrorResponse")
    assert set(schemas["MicConsoleTarget"]["properties"]) == {"kind"}
    assert set(schemas["MicNpcTarget"]["properties"]) == {"kind", "npcId", "scope"}
    assert set(schemas["MicNpcTarget"]["required"]) == {"kind", "npcId"}
    for model, fields in [("MicStatusResponse", {"holder", "revision"}),
                          ("MicAcquireResponse", {"holder", "revision", "evicted"})]:
        assert set(schemas[model]["properties"]) == fields
        assert set(schemas[model]["required"]) == fields
        assert schemas[model]["properties"]["revision"]["minimum"] == 0


def test_same_npc_test_and_live_windows_are_distinct_mic_holders(client):
    live = {"kind": "npc", "npcId": "npc-a"}
    prepare = live | {"scope": "prepare"}
    assert client.post("/api/mic/acquire", json=live).json()["holder"] == live
    switched = client.post("/api/mic/acquire", json=prepare).json()
    assert switched["evicted"] == live and switched["holder"] == prepare
    assert client.post("/api/mic/release", json=live).json()["holder"] == prepare
    assert client.post("/api/mic/release", json=prepare).json()["holder"] is None
