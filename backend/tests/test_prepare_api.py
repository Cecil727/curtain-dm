"""D5R2：备团页模组文件 HTTP 面（``/api/modules/*``）。

覆盖（任务卡 A5 / A6 的 HTTP 侧）：

- ``POST /api/modules/upload``：合法 txt / docx / pdf → 200 ``{taskId, fileName, sizeBytes}``、
  inbox 落盘形状（``<uuid8>-<安全化文件名>``）、``TaskManager.create`` 收到
  ``filePaths=[该绝对路径]``、``moduleName`` 省略即不传；
- 各 422 分支（白名单外 / 空文件 / 超限 / base64 非法 / fileName 空白或无扩展名）；
- 无激活档案 → 409 ``PROFILE_REQUIRED``（且不落盘、不建任务）；
- ``GET /api/modules/files``：inbox / archived 两态、目录缺失 = 空列表、无档案 409。

全 hermetic：``data_dir`` 指向 tmp，⛔ 不起服务、⛔ 不真跑 ingest 管线 / 向量化
（任务管理器用记录型测试替身，管线本体已有 D3R3 测试覆盖）。
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api import contracts as contracts_api
from app.api.modules import prepare as prepare_api
from app.core import config as config_core
from app.core.tasks import TaskManager, TaskSnapshot
from app.main import app

UPLOAD_PATH = "/api/modules/upload"
FILES_PATH = "/api/modules/files"

PROFILE_NAME = "备团档案甲"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


class RecordingManager(TaskManager):
    """记录 ``create`` 调用的任务管理器替身（⛔ 不调度执行体、不碰向量库）。"""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, dict[str, object]]] = []

    def create(self, kind: str, params: dict[str, object] | None = None, **kwargs: Any) -> TaskSnapshot:
        self.calls.append((kind, dict(params or {})))
        return TaskSnapshot(
            task_id=uuid4().hex,
            kind=kind,
            status="pending",
            created_at="2026-10-01T00:00:00+00:00",
            finished_at=None,
        )


@pytest.fixture()
def manager(monkeypatch: pytest.MonkeyPatch) -> RecordingManager:
    """把 api 模块的 ``_manager()`` 接缝换成记录型替身。"""
    instance = RecordingManager()
    monkeypatch.setattr(prepare_api, "_manager", lambda: instance)
    return instance


@pytest.fixture()
def active_profile(data_dir: Path) -> str:
    """建一个激活档案（HTTP 面据此解析 inbox / modules 路径）。"""
    config_core.create_profile(PROFILE_NAME)
    config_core.set_active_profile(PROFILE_NAME)
    return PROFILE_NAME


def _inbox_dir(data_dir: Path) -> Path:
    return data_dir / "save" / PROFILE_NAME / "inbox"


def _assert_error(response: Any, status: int, code: str) -> None:
    """统一错误体断言：顶层 ``{errorCode, message}``，⛔ 不套 detail 外壳。"""
    assert response.status_code == status
    body = response.json()
    assert set(body) == {"errorCode", "message"}
    assert body["errorCode"] == code
    assert isinstance(body["message"], str) and body["message"]
    assert "detail" not in body


# ---------------------------------------------------------------------------
# POST /api/modules/upload —— 正常路
# ---------------------------------------------------------------------------


def test_upload_txt_lands_in_inbox_and_creates_task(
    client: TestClient,
    data_dir: Path,
    active_profile: str,
    manager: RecordingManager,
) -> None:
    """200 + 契约键齐；inbox 落盘形状正确；TaskManager 收到该绝对路径。"""
    payload = "第一章 绿龙巢穴\n".encode("utf-8")
    response = client.post(
        UPLOAD_PATH,
        json={"fileName": "绿龙模组.txt", "contentBase64": _b64(payload)},
    )
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"taskId", "fileName", "sizeBytes"}
    assert body["fileName"] == "绿龙模组.txt"
    assert body["sizeBytes"] == len(payload)
    assert len(body["taskId"]) == 32

    # TaskManager.create：单文件单任务、kind 正确、moduleName 省略即不传
    assert len(manager.calls) == 1
    kind, params = manager.calls[0]
    assert kind == "module_ingest"
    assert set(params) == {"filePaths"}

    file_paths = params["filePaths"]
    assert isinstance(file_paths, list) and len(file_paths) == 1
    stored = Path(str(file_paths[0]))
    assert stored.is_absolute()
    assert stored.parent == _inbox_dir(data_dir)
    assert stored.is_file()
    assert stored.read_bytes() == payload

    # uuid8 前缀 + 安全化文件名
    name = stored.name
    prefix, _, leaf = name.partition("-")
    assert len(prefix) == 8 and int(prefix, 16) >= 0
    assert leaf == "绿龙模组.txt"


@pytest.mark.parametrize("extension", [".txt", ".docx", ".pdf", ".DOCX", ".PDF"])
def test_upload_accepts_whitelisted_extensions_case_insensitively(
    client: TestClient,
    data_dir: Path,
    active_profile: str,
    manager: RecordingManager,
    extension: str,
) -> None:
    """白名单三件套大小写不敏感；moduleName 透传时如实进入 params。"""
    response = client.post(
        UPLOAD_PATH,
        json={
            "fileName": f"绿龙{extension}",
            "contentBase64": _b64(b"payload"),
            "moduleName": "绿龙模组",
        },
    )
    assert response.status_code == 200
    assert response.json()["fileName"] == f"绿龙{extension}"
    _, params = manager.calls[0]
    assert params["moduleName"] == "绿龙模组"
    assert len(list(_inbox_dir(data_dir).iterdir())) == 1


def test_upload_blank_module_name_is_omitted(
    client: TestClient, active_profile: str, manager: RecordingManager
) -> None:
    """moduleName 空白 = 不传（⛔ 不在上传端点自行推导，管线按主文件名默认）。"""
    response = client.post(
        UPLOAD_PATH,
        json={"fileName": "a.txt", "contentBase64": _b64(b"x"), "moduleName": "   "},
    )
    assert response.status_code == 200
    _, params = manager.calls[0]
    assert "moduleName" not in params


@pytest.mark.parametrize(
    ("raw_name", "safe_name"),
    [
        ("../../evil.txt", "evil.txt"),
        ("C:\\mods\\a b*.txt", "a b-.txt"),
        ("dir/sub/绿龙 .txt", "绿龙 .txt"),
    ],
)
def test_upload_sanitizes_file_name(
    client: TestClient,
    active_profile: str,
    manager: RecordingManager,
    raw_name: str,
    safe_name: str,
) -> None:
    """安全化 = 只保留文件名部分 + 过滤路径分隔符与非法字符。"""
    response = client.post(
        UPLOAD_PATH,
        json={"fileName": raw_name, "contentBase64": _b64(b"x")},
    )
    assert response.status_code == 200
    assert response.json()["fileName"] == safe_name
    _, params = manager.calls[0]
    assert Path(str(params["filePaths"][0])).name.endswith(f"-{safe_name}")


# ---------------------------------------------------------------------------
# POST /api/modules/upload —— 422 / 409 分支
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("payload_body", "reason"),
    [
        ({"fileName": "   ", "contentBase64": _b64(b"x")}, "fileName 全空白"),
        ({"fileName": "", "contentBase64": _b64(b"x")}, "fileName 空串"),
        ({"fileName": "模组", "contentBase64": _b64(b"x")}, "无扩展名"),
        ({"fileName": "模组.md", "contentBase64": _b64(b"x")}, "白名单外"),
        ({"fileName": "../..", "contentBase64": _b64(b"x")}, "安全化后为空"),
        ({"fileName": "a.txt", "contentBase64": "not base64!!"}, "base64 非法"),
        ({"fileName": "a.txt", "contentBase64": ""}, "contentBase64 空串"),
        ({"fileName": "a.txt", "contentBase64": _b64(b"")}, "空文件（0 字节）"),
    ],
)
def test_upload_invalid_bodies_return_422(
    client: TestClient,
    active_profile: str,
    manager: RecordingManager,
    payload_body: dict[str, str],
    reason: str,
) -> None:
    """各 422 分支 → ``MODULE_UPLOAD_INVALID``，且不建任务。"""
    response = client.post(UPLOAD_PATH, json=payload_body)
    _assert_error(response, 422, "MODULE_UPLOAD_INVALID")
    assert manager.calls == [], reason


def test_upload_rejects_oversized_file(
    client: TestClient,
    active_profile: str,
    manager: RecordingManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """超限分支：用小阈值替身直接打校验点（⛔ 不真造 50MB 载荷）。"""
    monkeypatch.setattr(prepare_api, "MAX_UPLOAD_BYTES", 16)
    response = client.post(
        UPLOAD_PATH,
        json={"fileName": "a.txt", "contentBase64": _b64(b"x" * 17)},
    )
    _assert_error(response, 422, "MODULE_UPLOAD_INVALID")
    assert manager.calls == []


def test_upload_size_limit_is_50mb() -> None:
    """真实阈值常量 = 50MB（校验分支用的是同一常量）。"""
    assert prepare_api.MAX_UPLOAD_BYTES == 50 * 1024 * 1024


def test_upload_without_active_profile_returns_409(
    client: TestClient, data_dir: Path, manager: RecordingManager
) -> None:
    """无激活档案 → 409 PROFILE_REQUIRED；且不落盘、不建任务。"""
    response = client.post(
        UPLOAD_PATH, json={"fileName": "a.txt", "contentBase64": _b64(b"x")}
    )
    _assert_error(response, 409, "PROFILE_REQUIRED")
    assert manager.calls == []
    assert not (data_dir / "save").exists()


def test_upload_maps_profile_required_raised_by_manager(
    client: TestClient, active_profile: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """防御分支：TaskManager.create 抛 ProfileRequiredError → 同码 409（薄子类开关生效）。"""

    class _RaisingManager(TaskManager):
        def create(self, kind: str, params: dict[str, object] | None = None, **kwargs: Any) -> TaskSnapshot:
            raise config_core.ProfileRequiredError("没有激活的模组档案")

    monkeypatch.setattr(prepare_api, "_manager", lambda: _RaisingManager())
    response = client.post(
        UPLOAD_PATH, json={"fileName": "a.txt", "contentBase64": _b64(b"x")}
    )
    _assert_error(response, 409, "PROFILE_REQUIRED")


# ---------------------------------------------------------------------------
# GET /api/modules/files
# ---------------------------------------------------------------------------


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def test_files_lists_inbox_and_archived(
    client: TestClient, data_dir: Path, active_profile: str
) -> None:
    """inbox 扁平 + modules 递归两态；``name`` / ``moduleName`` / ``stage`` 正确。"""
    profile_dir = data_dir / "save" / PROFILE_NAME
    _write(profile_dir / "inbox" / "aaaa1111-绿龙模组.txt", "待归档")
    _write(profile_dir / "modules" / "绿龙模组" / "main.txt", "主文件")
    _write(profile_dir / "modules" / "绿龙模组" / "第一章" / "绿龙.txt", "嵌套")

    response = client.get(FILES_PATH)
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"files"}
    files = body["files"]
    assert all(
        set(item) == {"name", "moduleName", "sizeBytes", "stage"} for item in files
    )
    assert files == sorted(files, key=lambda item: item["name"].casefold())

    by_name = {item["name"]: item for item in files}
    assert by_name["aaaa1111-绿龙模组.txt"] == {
        "name": "aaaa1111-绿龙模组.txt",
        "moduleName": None,
        "sizeBytes": len("待归档".encode("utf-8")),
        "stage": "inbox",
    }
    assert by_name["main.txt"]["stage"] == "archived"
    assert by_name["main.txt"]["moduleName"] == "绿龙模组"
    assert by_name["第一章/绿龙.txt"]["stage"] == "archived"
    assert by_name["第一章/绿龙.txt"]["moduleName"] == "绿龙模组"
    assert len(files) == 3


def test_files_hides_inbox_copy_with_archived_basename(
    client: TestClient, data_dir: Path, active_profile: str
) -> None:
    """同名历史 inbox 副本仅从清单隐藏；嵌套归档与不同名 inbox 正常显示。"""
    profile_dir = data_dir / "save" / PROFILE_NAME
    duplicate = profile_dir / "inbox" / "abcd1234-同名.txt"
    pending = profile_dir / "inbox" / "仍待归档.txt"
    archived = profile_dir / "modules" / "模组甲" / "章节" / duplicate.name
    _write(duplicate, "历史副本")
    _write(pending, "等待投喂")
    _write(archived, "已归档")

    response = client.get(FILES_PATH)
    assert response.status_code == 200
    assert response.json()["files"] == [
        {
            "name": "仍待归档.txt",
            "moduleName": None,
            "sizeBytes": len("等待投喂".encode("utf-8")),
            "stage": "inbox",
        },
        {
            "name": "章节/abcd1234-同名.txt",
            "moduleName": "模组甲",
            "sizeBytes": len("已归档".encode("utf-8")),
            "stage": "archived",
        },
    ]
    assert duplicate.is_file()
    assert archived.is_file()


def test_files_empty_when_directories_missing(
    client: TestClient, active_profile: str
) -> None:
    """两处目录都不存在 → 200 空列表（⛔ 不 404）。"""
    response = client.get(FILES_PATH)
    assert response.status_code == 200
    assert response.json() == {"files": []}


def test_files_empty_when_directories_present_but_empty(
    client: TestClient, data_dir: Path, active_profile: str
) -> None:
    """目录存在但无文件 → 同样是空列表。"""
    (data_dir / "save" / PROFILE_NAME / "inbox").mkdir(parents=True, exist_ok=True)
    (data_dir / "save" / PROFILE_NAME / "modules" / "空模组").mkdir(
        parents=True, exist_ok=True
    )
    response = client.get(FILES_PATH)
    assert response.status_code == 200
    assert response.json() == {"files": []}


def test_files_without_active_profile_returns_409(client: TestClient) -> None:
    """无激活档案 → 409 PROFILE_REQUIRED（不是空列表）。"""
    _assert_error(client.get(FILES_PATH), 409, "PROFILE_REQUIRED")


# ---------------------------------------------------------------------------
# 契约面 / 接线姿势
# ---------------------------------------------------------------------------


def test_openapi_declares_module_paths_and_schemas() -> None:
    """OpenAPI：两条路径 + 四个契约模型 + 409 / 422 错误体声明。"""
    schema = app.openapi()
    assert {UPLOAD_PATH, FILES_PATH} <= set(schema["paths"])
    components = schema["components"]["schemas"]
    for name in (
        "ModuleUploadRequest",
        "ModuleUploadResponse",
        "ModuleFilePayload",
        "ModuleFilesResponse",
    ):
        assert name in components
    upload_op = schema["paths"][UPLOAD_PATH]["post"]
    assert "409" in upload_op["responses"] and "422" in upload_op["responses"]
    assert "409" in schema["paths"][FILES_PATH]["get"]["responses"]


def test_route_class_follows_contracts_single_source() -> None:
    """薄子类接线：契约机制单一出处 + 本轮唯一新增码 + 复用 PROFILE_REQUIRED。"""
    assert issubclass(prepare_api._ModulesApiRoute, contracts_api.ContractApiRoute)
    assert prepare_api.router.route_class is prepare_api._ModulesApiRoute
    assert prepare_api._ModulesApiRoute.default_validation_error_code == "MODULE_UPLOAD_INVALID"
    assert prepare_api._ModulesApiRoute.handle_profile_required is True
    assert prepare_api._ModulesApiRoute.profile_required_error_code == "PROFILE_REQUIRED"
    assert prepare_api._ApiError is contracts_api.ApiError
    assert prepare_api.ApiErrorResponse is contracts_api.ApiErrorResponse

    source = Path(prepare_api.__file__).read_text(encoding="utf-8")
    for forbidden in ("def _error_response(", "def _describe_request_error(", "class _ApiError("):
        assert forbidden not in source


def test_error_code_constant_single_new_code() -> None:
    """本轮恰一个新增码，且与既有任务层码互不重叠。"""
    assert prepare_api.ERROR_CODE_MODULE_UPLOAD_INVALID == "MODULE_UPLOAD_INVALID"
    assert prepare_api.INBOX_DIRNAME == "inbox"
