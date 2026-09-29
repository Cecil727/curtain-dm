"""幕间修复包 A：D4-S1/S2/S3/S5 的回归测试。

全部用例均为 hermetic：使用 ``tmp_path`` / 合成损坏文件 / monkeypatch，
⛔ 不读取真实资源库、⛔ 不调用 LLM、⛔ 不起 server。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core import config as config_core
from app.core.console import chat as chat_core
from app.core.console import knowledge, session_store


def _create_and_activate(client: TestClient, name: str) -> None:
    created = client.post("/api/system/profiles", json={"name": name})
    assert created.status_code == 200
    activated = client.post("/api/system/profiles/active", json={"name": name})
    assert activated.status_code == 200


# ---------------------------------------------------------------------------
# D4-S1：模组库损坏 / 全局库损坏的错误文案分口径
# ---------------------------------------------------------------------------


def test_module_corpus_garbage_reports_refeed_guidance(data_dir: Path) -> None:
    """模组库文件存在但为垃圾字节：显式 CorpusUnavailableError 并引导重新投喂。"""
    config_core.create_profile("损坏模组档案")
    db_path = knowledge.module_kb_path("损坏模组档案")
    db_path.write_bytes(b"not a sqlite database")

    with pytest.raises(knowledge.CorpusUnavailableError) as error:
        knowledge._search_module("火球术", profile="损坏模组档案", top_k=3)

    message = str(error.value)
    assert str(db_path) in message
    assert "模组知识库不可用" in message
    assert "重新投喂" in message


def test_global_corpus_garbage_reports_global_path_without_refeed(
    tmp_path: Path, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """全局库文件损坏：含全局库路径，但不误导向「重新投喂模组」。"""
    resources_root = tmp_path / "resources"
    db_path = resources_root / config_core.CORPUS_GPL_DIRNAME / "db" / "corpus-global.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db_path.write_bytes(b"not a sqlite database")
    monkeypatch.setenv(config_core.RESOURCES_DIR_ENV_VAR, str(resources_root))

    with pytest.raises(knowledge.CorpusUnavailableError) as error:
        knowledge.search_scope("火球术", scope=knowledge.SCOPE_GLOBAL, top_k=3)

    message = str(error.value)
    assert str(db_path) in message
    assert "全局知识库" in message
    assert "重新投喂" not in message

    with pytest.raises(knowledge.CorpusUnavailableError) as console_error:
        knowledge.search_console_knowledge("火球术", profile=None, top_k=3)

    console_message = str(console_error.value)
    assert str(db_path) in console_message
    assert "全局知识库" in console_message
    assert "重新投喂" not in console_message


# ---------------------------------------------------------------------------
# D4-S2：档案目录被文件锁占用 → core 异常 / HTTP 409 PROFILE_BUSY
# ---------------------------------------------------------------------------


def test_delete_profile_rmtree_permission_error_raises_profile_busy(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """rmtree 遇 PermissionError：core 层显式 ProfileBusyError，⛔ 不漏裸 OSError。"""
    config_core.create_profile("锁定档案")

    def _locked(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("simulated file lock")

    monkeypatch.setattr(config_core.shutil, "rmtree", _locked)

    with pytest.raises(config_core.ProfileBusyError) as error:
        config_core.delete_profile("锁定档案")

    assert "档案目录文件被占用" in str(error.value)
    assert "PermissionError" in str(error.value)
    assert config_core.resolve_profile_path("锁定档案").is_dir()


def test_delete_profile_file_lock_maps_to_api_409_profile_busy(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """api 层 DELETE：文件锁导致删除失败 → 409 + 顶层 errorCode=PROFILE_BUSY。"""
    _create_and_activate(client, "锁定档案")

    def _locked(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("simulated file lock")

    monkeypatch.setattr(config_core.shutil, "rmtree", _locked)
    response = client.delete("/api/system/profiles/锁定档案")

    assert response.status_code == 409
    body = response.json()
    assert body["errorCode"] == "PROFILE_BUSY"
    assert set(body) == {"errorCode", "message"}
    assert config_core.resolve_profile_path("锁定档案").is_dir()


# ---------------------------------------------------------------------------
# D4-S3：半合法 session.json → core 预检 / api 契约裁定
# ---------------------------------------------------------------------------


def _valid_session_message() -> dict[str, object]:
    return {
        "role": "user",
        "content": "问题",
        "thinking": None,
        "references": [],
        "intent": None,
        "placeholder": False,
        "message": None,
        "finishReason": None,
        "aborted": False,
        "timestamp": "2026-09-29T00:00:00+00:00",
    }


def _write_session(profile: str, message: dict[str, object]) -> Path:
    path = session_store.session_path(profile)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"version": 1, "messages": [message]}, ensure_ascii=False),
        encoding="utf-8",
    )
    return path


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda item: item.pop("timestamp"), id="missing-timestamp"),
        pytest.param(lambda item: item.__setitem__("content", 42), id="non-string-content"),
        pytest.param(
            lambda item: item.__setitem__("references", "not-a-list"),
            id="non-list-references",
        ),
    ],
)
def test_load_messages_rejects_half_valid_session(
    data_dir: Path, mutate: Callable[[dict[str, object]], object]
) -> None:
    """缺 timestamp / content 非 str / references 非 list → SessionCorruptError。"""
    config_core.create_profile("半合法会话档案")
    message = _valid_session_message()
    mutate(message)
    _write_session("半合法会话档案", message)

    with pytest.raises(session_store.SessionCorruptError):
        session_store.load_messages("半合法会话档案")


def test_session_precheck_pass_but_contract_mismatch_maps_to_500_config_invalid(
    client: TestClient,
) -> None:
    """core 预检放行但响应契约不合法（content=null）→ 500 CONFIG_INVALID，非裸 500。"""
    _create_and_activate(client, "契约漂移档案")
    message = _valid_session_message()
    message["content"] = None
    _write_session("契约漂移档案", message)

    response = client.get("/api/console/session")

    assert response.status_code == 500
    body = response.json()
    assert body["errorCode"] == "CONFIG_INVALID"
    assert "会话文件消息结构与契约不符" in body["message"]
    assert "detail" not in body


# ---------------------------------------------------------------------------
# D4-S5：残留目录指引 / 已删档案不被落盘路径复活
# ---------------------------------------------------------------------------


def test_create_profile_residual_directory_reports_manual_cleanup(
    data_dir: Path,
) -> None:
    """目录存在但无合法 meta：ProfileExistsError 给出「残留目录」手动清理指引。"""
    residual_dir = config_core.get_save_dir() / "残留档案"
    residual_dir.mkdir(parents=True, exist_ok=True)
    (residual_dir / "orphan.txt").write_text("keep-me", encoding="utf-8")

    with pytest.raises(config_core.ProfileExistsError) as error:
        config_core.create_profile("残留档案")

    message = str(error.value)
    assert "残留目录" in message
    assert "请手动删除该目录后重试" in message
    assert (residual_dir / "orphan.txt").read_text(encoding="utf-8") == "keep-me"


def test_persist_turn_does_not_revive_profile_without_meta(data_dir: Path) -> None:
    """档案目录残留但 meta 缺失：_persist_turn_sync 直接放弃，不新建 session。"""
    config_core.create_profile("幽灵档案")
    save_dir = config_core.get_save_dir()
    profile_dir = config_core.resolve_profile_path("幽灵档案")
    (profile_dir / config_core.PROFILE_META_FILENAME).unlink()
    before = sorted(str(item.relative_to(save_dir)) for item in save_dir.rglob("*"))

    chat_core._persist_turn_sync(
        "幽灵档案",
        "问题",
        content="回答",
        finish_reason="stop",
    )

    after = sorted(str(item.relative_to(save_dir)) for item in save_dir.rglob("*"))
    assert after == before
    assert not (profile_dir / session_store.SESSION_DIRNAME).exists()
