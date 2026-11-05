"""D5R1：预设库 HTTP 面（``/api/presets/*``）。

覆盖（A6~A8 的 HTTP 侧）：五端点正常路 + 错误分支（422 PRESET_INVALID /
404 PRESET_NOT_FOUND / 500 CONFIG_INVALID 复用码）、顶层错误体形状、
契约单一出处（薄子类接线，⛔ 不复刻六件套）、路由已挂载。全 hermetic。
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api import contracts as contracts_api
from app.api.modules import presets as presets_api
from app.core.presets import library as preset_library

LIBRARY_PATH = "/api/presets/library"


def _b64(payload: bytes) -> str:
    return base64.b64encode(payload).decode("ascii")


def _png(size: int = 8) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"\x00" * size


def _card_text(**data: Any) -> str:
    return json.dumps({"spec": "chara_card_v2", "data": data}, ensure_ascii=False)


def _import(client: TestClient, name: str = "导入彩蛋人物") -> dict[str, Any]:
    response = client.post(
        "/api/presets/import",
        json={"contentJson": _card_text(name=name, description="描述", tags=["测试"])},
    )
    assert response.status_code == 200
    return response.json()["character"]


def _group(body: dict[str, Any], group_id: str) -> dict[str, Any]:
    return next(group for group in body["groups"] if group["id"] == group_id)


# ---------------------------------------------------------------------------
# 正常路
# ---------------------------------------------------------------------------


def test_library_endpoint_shape_and_counts(client: TestClient) -> None:
    """三组 13+5+0；人物项键齐、⛔ 不含立绘字节；社区组带叠甲声明。"""
    response = client.get(LIBRARY_PATH)
    assert response.status_code == 200
    body = response.json()

    assert set(body) == {"version", "initializedAt", "groups"}
    assert [group["id"] for group in body["groups"]] == ["community", "races", "custom"]
    assert [group["count"] for group in body["groups"]] == [13, 5, 0]

    community = _group(body, "community")
    assert community["title"] == "经典传奇人物"
    assert "非威世智官方设定" in community["disclaimer"]
    assert _group(body, "custom")["disclaimer"] is None

    character = community["characters"][0]
    assert set(character) == {
        "id",
        "name",
        "group",
        "builtin",
        "hasPortrait",
        "description",
        "note",
        "source",
        "importedAt",
    }
    assert character["builtin"] is True
    assert character["hasPortrait"] is True
    assert character["source"] == "seed"
    assert character["importedAt"] is None
    assert "base64" not in json.dumps(body)


def test_import_lands_in_custom_group_and_is_listed(client: TestClient) -> None:
    """导入一个 v2 → 200 新人物；再次 GET library 出现在自定义组。"""
    character = _import(client, name="  测试彩蛋  ")

    assert character["group"] == "custom"
    assert character["name"] == "测试彩蛋"
    assert character["builtin"] is False
    assert character["hasPortrait"] is False
    assert character["source"] == "import"
    assert character["importedAt"]

    body = client.get(LIBRARY_PATH).json()
    custom = _group(body, "custom")
    assert custom["count"] == 1
    assert [item["id"] for item in custom["characters"]] == [character["id"]]


def test_portrait_upload_and_read_cycle(client: TestClient, data_dir: Path) -> None:
    """上传立绘 → hasPortrait=true → GET 返回字节且 Content-Type = mimeType。"""
    character = _import(client)
    payload = _png(24)

    uploaded = client.post(
        f"/api/presets/{character['id']}/portrait",
        json={"imageBase64": _b64(payload), "mimeType": "image/png"},
    )
    assert uploaded.status_code == 200
    assert uploaded.json()["character"]["hasPortrait"] is True

    image = client.get(f"/api/presets/{character['id']}/portrait")
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"
    assert image.content == payload

    portrait_file = preset_library.get_portrait_path(character["id"], "png")
    assert portrait_file.is_file()
    assert portrait_file.parent.parent == preset_library.get_presets_dir()
    assert data_dir in portrait_file.parents


def test_delete_character_removes_portrait_and_is_idempotent(client: TestClient) -> None:
    """DELETE → 204 且连带删立绘；再次 DELETE → 404 PRESET_NOT_FOUND。"""
    character = _import(client)
    client.post(
        f"/api/presets/{character['id']}/portrait",
        json={"imageBase64": _b64(_png(8)), "mimeType": "image/webp"},
    )
    portrait_file = preset_library.get_portrait_path(character["id"], "webp")
    assert portrait_file.is_file()

    deleted = client.delete(f"/api/presets/{character['id']}")
    assert deleted.status_code == 204
    assert deleted.content == b""
    assert not portrait_file.exists()

    again = client.delete(f"/api/presets/{character['id']}")
    assert again.status_code == 404
    assert again.json()["errorCode"] == "PRESET_NOT_FOUND"
    assert _group(client.get(LIBRARY_PATH).json(), "custom")["count"] == 0


def test_builtin_seed_character_deletable_over_http(client: TestClient) -> None:
    """内置占位人物同样可删（PRD §7.3 逐人物删除不限组），且删除永久生效。"""
    assert client.delete("/api/presets/race-elf").status_code == 204
    assert [group["count"] for group in client.get(LIBRARY_PATH).json()["groups"]] == [13, 4, 0]


# ---------------------------------------------------------------------------
# 错误分支
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "content_json",
    [
        "{ not json",
        json.dumps({"spec": "chara_card_v1", "data": {"name": "旧版"}}),
        json.dumps({"spec": "chara_card_v2", "data": {"name": "   "}}),
        json.dumps({"spec": "chara_card_v2", "data": {}}),
    ],
)
def test_import_invalid_content_is_422(client: TestClient, content_json: str) -> None:
    """JSON 损坏 / spec 不符 / name 空 → 422 PRESET_INVALID（顶层 errorCode+message）。"""
    response = client.post("/api/presets/import", json={"contentJson": content_json})
    assert response.status_code == 422
    body = response.json()
    assert set(body) == {"errorCode", "message"}
    assert body["errorCode"] == "PRESET_INVALID"
    assert body["message"]


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"contentJson": ""},
        {"contentJson": "{ not json", "unexpected": 1},
        {"contentJson": _card_text(name="超限", description="d" * preset_library.MAX_JSON_BYTES)},
    ],
)
def test_import_request_shape_violations_are_422(
    client: TestClient, payload: dict[str, Any]
) -> None:
    """请求体缺字段 / 空串 / 未知字段 / 超 1MB → 422 PRESET_INVALID（⛔ 不静默截断）。"""
    response = client.post("/api/presets/import", json=payload)
    assert response.status_code == 422
    assert response.json()["errorCode"] == "PRESET_INVALID"


@pytest.mark.parametrize(
    "payload",
    [
        {"imageBase64": _b64(_png(4)), "mimeType": "image/gif"},
        {"imageBase64": _b64(_png(4)), "mimeType": "image/svg+xml"},
        {"imageBase64": "!!!not-base64!!!", "mimeType": "image/png"},
        {"imageBase64": "", "mimeType": "image/png"},
        {"imageBase64": _b64(b"\x00" * (preset_library.MAX_PORTRAIT_BYTES + 1)), "mimeType": "image/png"},
        {},
    ],
)
def test_portrait_upload_invalid_payload_is_422(
    client: TestClient, payload: dict[str, Any]
) -> None:
    """非白名单 mime / base64 非法 / 空 / 解码后超 5MB / 缺字段 → 422 PRESET_INVALID。"""
    character = _import(client)
    response = client.post(f"/api/presets/{character['id']}/portrait", json=payload)
    assert response.status_code == 422
    body = response.json()
    assert set(body) == {"errorCode", "message"}
    assert body["errorCode"] == "PRESET_INVALID"
    assert client.get(LIBRARY_PATH).json()["groups"][2]["characters"][0]["hasPortrait"] is False


def test_not_found_branches_return_404(client: TestClient) -> None:
    """GET 立绘 / POST 立绘 / DELETE 不存在 id → 404 PRESET_NOT_FOUND。"""
    missing = "no-such-character"

    for response in (
        client.get(f"/api/presets/{missing}/portrait"),
        client.post(
            f"/api/presets/{missing}/portrait",
            json={"imageBase64": _b64(_png(4)), "mimeType": "image/png"},
        ),
        client.delete(f"/api/presets/{missing}"),
    ):
        assert response.status_code == 404
        body = response.json()
        assert set(body) == {"errorCode", "message"}
        assert body["errorCode"] == "PRESET_NOT_FOUND"


def test_get_portrait_without_portrait_is_404(client: TestClient) -> None:
    """人物存在但无立绘 → 404 PRESET_NOT_FOUND（与「无此人」同码）。"""
    response = client.get("/api/presets/race-human/portrait")
    assert response.status_code == 404
    assert response.json()["errorCode"] == "PRESET_NOT_FOUND"


def test_corrupt_index_reuses_config_invalid(client: TestClient, data_dir: Path) -> None:
    """索引损坏 → 500 CONFIG_INVALID（复用既有码，⛔ 不新增第三个错误码）。"""
    path = preset_library.get_library_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ not json", encoding="utf-8")

    response = client.get(LIBRARY_PATH)
    assert response.status_code == 500
    body = response.json()
    assert set(body) == {"errorCode", "message"}
    assert body["errorCode"] == "CONFIG_INVALID"


# ---------------------------------------------------------------------------
# 契约 / 接线锁
# ---------------------------------------------------------------------------


def test_preset_error_codes_are_exactly_two() -> None:
    """本轮新增码恰好两个（D5R1 红线：其余一律复用既有码）。"""
    assert presets_api.ERROR_CODE_PRESET_INVALID == "PRESET_INVALID"
    assert presets_api.ERROR_CODE_PRESET_NOT_FOUND == "PRESET_NOT_FOUND"


def test_presets_module_uses_contracts_single_source() -> None:
    """错误机制单一出处：薄子类接线，⛔ 不复刻六件套、⛔ 不从 system 取。"""
    source = Path(presets_api.__file__).read_text(encoding="utf-8")
    assert "def _error_response(" not in source
    assert "def _describe_request_error(" not in source
    assert "class _ApiError(" not in source
    assert "from app.api.modules.system import" not in source
    assert presets_api.ApiErrorResponse is contracts_api.ApiErrorResponse
    assert presets_api._ApiError is contracts_api.ApiError
    assert issubclass(presets_api._PresetsApiRoute, contracts_api.ContractApiRoute)
    assert (
        presets_api._PresetsApiRoute.default_validation_error_code
        == presets_api.ERROR_CODE_PRESET_INVALID
    )


def test_preset_routes_are_mounted() -> None:
    """五端点均已挂进 app（main.py 一行聚合注册）。"""
    from app.main import app

    paths = app.openapi()["paths"]
    assert "/api/presets/library" in paths
    assert "/api/presets/import" in paths
    assert "/api/presets/{characterId}/portrait" in paths
    assert set(paths["/api/presets/{characterId}"]) == {"delete"}
    assert set(paths["/api/presets/{characterId}/portrait"]) == {"get", "post"}
    assert set(paths["/api/presets/library"]) == {"get"}
    assert set(paths["/api/presets/import"]) == {"post"}


def test_library_endpoint_has_no_archive_coupling(client: TestClient, data_dir: Path) -> None:
    """全局数据口径：预设库落 ``<data_dir>/presets/``，⛔ 不建 save/ 档案目录。"""
    client.get(LIBRARY_PATH)
    assert (data_dir / "presets" / "library.json").is_file()
    assert not (data_dir / "save").exists()
