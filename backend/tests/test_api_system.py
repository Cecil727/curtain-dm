"""``/api/system`` 接口层测试（进程内 TestClient，⛔ 不绑端口）。

覆盖验收要求：配置持久化跨「重启」、脱敏、apiKey 三态、实时落盘、
档案互不干扰、非法名/重名/不存在三态 errorCode、archivePolicy 校验。
"""

from __future__ import annotations

import json
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from app.core import config as config_core

# ⛔ 非真实凭据（测试专用假值）。
DUMMY_KEY = "sk-dummy-not-a-real-credential-0001"
OTHER_KEY = "sk-dummy-not-a-real-credential-0002"


def _stored_config() -> dict[str, object]:
    """读磁盘上的 ``config.json``（明文 Key 允许存在的唯一落点，用于断言三态）。"""
    return json.loads(config_core.get_config_path().read_text(encoding="utf-8"))


def test_packaged_webview_can_connect_and_save_config(client: TestClient) -> None:
    origin = "http://tauri.localhost"
    health = client.get("/api/health", headers={"Origin": origin})
    assert health.status_code == 200
    assert health.headers["access-control-allow-origin"] == origin

    preflight = client.options(
        "/api/system/config",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "PUT",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == origin
    assert "PUT" in preflight.headers["access-control-allow-methods"]

    saved = client.put(
        "/api/system/config",
        headers={"Origin": origin},
        json={"llm": {"global": {"model": "local-test-model"}}},
    )
    assert saved.status_code == 200
    assert saved.headers["access-control-allow-origin"] == origin
    assert saved.json()["llm"]["global"]["model"] == "local-test-model"


def test_config_does_not_allow_other_web_origins(client: TestClient) -> None:
    origin = "https://example.com"
    response = client.get("/api/system/config", headers={"Origin": origin})
    assert "access-control-allow-origin" not in response.headers

    preflight = client.options(
        "/api/system/config",
        headers={"Origin": origin, "Access-Control-Request-Method": "PUT"},
    )
    assert preflight.status_code == 400
    assert "access-control-allow-origin" not in preflight.headers


def test_get_config_defaults_are_camel_case(client: TestClient) -> None:
    """GET /config：默认值 + camelCase 字段名（对齐前端 settings.ts 的 LlmConfig 形状）。"""
    response = client.get("/api/system/config")
    assert response.status_code == 200
    assert response.json() == {
        "llm": {
            "mode": "global",
            "global": {
                "baseUrl": "https://api.deepseek.com",
                "model": "deepseek-flash",
                "hasApiKey": False,
                "reasoningModel": None,
            },
            "pages": {"play": None, "prepare": None, "npc": None},
        },
        # R3 新增：生成参数（PRD v2.10 单次回复长度上限；无秘密，原样透出）
        "generation": {"consoleMaxTokens": 12_288, "npcMaxTokens": 8192},
        "archivePolicy": "never",
        "activeProfile": None,
        "showOriginalModuleName": True,
        "memoryPointsEnabled": False,
        "npcPortraitStyle": "official",
    }
    assert "apiKey" not in response.text and "api_key" not in response.text


def test_put_config_persists_across_client_restart(
    make_client: Callable[[], TestClient],
) -> None:
    """写入的配置在同一 data_dir 的「第二个应用实例」里读回一致（跨重启持久化）。"""
    first_client = make_client()
    response = first_client.put(
        "/api/system/config",
        json={
            "llm": {
                "mode": "per_page",
                "global": {"baseUrl": "https://api.example.com/v1", "model": "custom-model"},
                "pages": {"play": {"apiKey": DUMMY_KEY}},
            },
            "archivePolicy": "never",
        },
    )
    assert response.status_code == 200

    restarted_client = make_client()
    body = restarted_client.get("/api/system/config").json()
    assert body["llm"]["mode"] == "per_page"
    assert body["llm"]["global"]["baseUrl"] == "https://api.example.com/v1"
    assert body["llm"]["global"]["model"] == "custom-model"
    assert body["llm"]["pages"]["play"]["hasApiKey"] is True
    assert body["llm"]["pages"]["prepare"] is None
    assert body["archivePolicy"] == "never"


def test_api_key_never_leaves_the_backend(client: TestClient) -> None:
    """脱敏红线：写入 Key 后，任何 HTTP 响应全文都不含明文，只回 hasApiKey。"""
    write = client.put("/api/system/config", json={"llm": {"global": {"apiKey": DUMMY_KEY}}})
    assert write.status_code == 200
    assert DUMMY_KEY not in write.text
    assert write.json()["llm"]["global"]["hasApiKey"] is True

    read = client.get("/api/system/config")
    assert DUMMY_KEY not in read.text
    assert read.json()["llm"]["global"]["hasApiKey"] is True

    # 错误响应同样不许漏：Key 与非法字段同请求时，只报字段路径与错误类型
    invalid = client.put(
        "/api/system/config",
        json={"llm": {"global": {"apiKey": DUMMY_KEY, "model": ""}}},
    )
    assert invalid.status_code == 422
    assert DUMMY_KEY not in invalid.text

    assert DUMMY_KEY not in client.get("/api/system/profiles").text


def test_api_key_three_state_semantics(client: TestClient) -> None:
    """apiKey 三态：省略=不变 / null=清除 / 非空=覆盖（以磁盘配置为证）。"""
    client.put("/api/system/config", json={"llm": {"global": {"apiKey": DUMMY_KEY}}})

    # 省略：只改 model，Key 保留
    client.put("/api/system/config", json={"llm": {"global": {"model": "deepseek-chat"}}})
    stored = _stored_config()
    assert stored["llm"]["global"]["apiKey"] == DUMMY_KEY  # type: ignore[index]
    assert stored["llm"]["global"]["model"] == "deepseek-chat"  # type: ignore[index]

    # null：清除
    client.put("/api/system/config", json={"llm": {"global": {"apiKey": None}}})
    assert _stored_config()["llm"]["global"]["apiKey"] is None  # type: ignore[index]
    assert client.get("/api/system/config").json()["llm"]["global"]["hasApiKey"] is False

    # 非空：覆盖
    client.put("/api/system/config", json={"llm": {"global": {"apiKey": OTHER_KEY}}})
    assert _stored_config()["llm"]["global"]["apiKey"] == OTHER_KEY  # type: ignore[index]


def test_config_is_flushed_immediately_with_plaintext_key_on_disk(client: TestClient) -> None:
    """实时落盘：PUT 前磁盘无配置文件，PUT 后立即有完整配置（含明文 Key）。"""
    config_path = config_core.get_config_path()
    assert not config_path.exists()

    client.put("/api/system/config", json={"llm": {"global": {"apiKey": DUMMY_KEY}}})
    assert config_path.is_file()
    assert (
        json.loads(config_path.read_text(encoding="utf-8"))["llm"]["global"]["apiKey"]
        == DUMMY_KEY
    )
    # 原子写：同目录不留任何临时文件（D2-R4 启动迁移会额外创建全局 db/ 目录）
    assert sorted(p.name for p in config_path.parent.iterdir() if p.is_file()) == [
        config_core.CONFIG_FILENAME
    ]


def test_put_config_is_partial_and_page_scoped(client: TestClient) -> None:
    """部分更新：只动传了的字段；分页面配置逐页合并、可单独清空。"""
    client.put(
        "/api/system/config",
        json={
            "llm": {
                "global": {"baseUrl": "https://api.deepseek.com", "model": "deepseek-flash"},
                "pages": {"prepare": {"model": "deepseek-chat"}},
            }
        },
    )
    body = client.put("/api/system/config", json={"archivePolicy": "auto"}).json()
    assert body["archivePolicy"] == "auto"
    assert body["llm"]["global"]["baseUrl"] == "https://api.deepseek.com"
    assert body["llm"]["pages"]["prepare"]["model"] == "deepseek-chat"
    assert body["llm"]["pages"]["play"] is None

    cleared = client.put("/api/system/config", json={"llm": {"pages": {"prepare": None}}}).json()
    assert cleared["llm"]["pages"]["prepare"] is None


@pytest.mark.parametrize(
    "payload",
    [
        {"llm": {"mode": "per-config"}},
        {"archivePolicy": "sometimes"},
        {"npcPortraitStyle": "unknown"},
        {"npcPortraitStyle": None},
        {"llm": {"global": {"baseUrl": "ftp://api.deepseek.com"}}},
        {"llm": {"global": {"baseUrl": ""}}},
        {"llm": {"global": {"baseUrl": None}}},
        {"llm": {"pages": {"unknown": None}}},
        {"llm": {"global": {"unknownField": 1}}},
    ],
)
def test_put_config_invalid_values_return_422(
    client: TestClient, payload: dict[str, object]
) -> None:
    """非法取值 → 422 + errorCode=CONFIG_INVALID，且不落盘（失败不留半份配置）。"""
    response = client.put("/api/system/config", json=payload)
    assert response.status_code == 422
    body = response.json()
    assert body["errorCode"] == "CONFIG_INVALID"
    assert isinstance(body["message"], str) and body["message"]
    assert not config_core.get_config_path().exists()


def test_npc_portrait_style_defaults_and_persists(client, make_client):
    config_path = config_core.get_config_path()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    old_config = '{"archivePolicy":"auto"}'
    config_path.write_text(old_config, encoding="utf-8")
    url = "/api/system/config"
    assert client.get(url).json()["npcPortraitStyle"] == "official"
    assert config_path.read_text(encoding="utf-8") == old_config
    assert client.put(url, json={"npcPortraitStyle": "oil"}).json()["npcPortraitStyle"] == "oil"
    assert _stored_config()["npcPortraitStyle"] == "oil"
    reopened = make_client()
    assert reopened.get(url).json()["npcPortraitStyle"] == "oil"
    assert reopened.put(url, json={"archivePolicy": "ask"}).json()["npcPortraitStyle"] == "oil"
    assert reopened.put(url, json={"npcPortraitStyle": "official"}).json()["npcPortraitStyle"] == "official"


def test_create_two_profiles_are_isolated(client: TestClient) -> None:
    """同一模组两个档案并存、各自独立；A 里写文件不影响 B。"""
    first = client.post("/api/system/profiles", json={"name": "  模组A-第一次  "})
    assert first.status_code == 200
    assert first.json()["name"] == "模组A-第一次"  # 去首尾空格后落库
    second = client.post("/api/system/profiles", json={"name": "模组A-重开团"})
    assert second.status_code == 200

    listed = client.get("/api/system/profiles").json()
    assert [item["name"] for item in listed] == ["模组A-第一次", "模组A-重开团"]
    assert all(item["isActive"] is False for item in listed)
    assert listed[0]["createdAt"] <= listed[1]["createdAt"]

    save_dir = config_core.get_save_dir()
    assert sorted(p.name for p in save_dir.iterdir()) == ["模组A-第一次", "模组A-重开团"]
    first_meta = json.loads(
        (save_dir / "模组A-第一次" / config_core.PROFILE_META_FILENAME).read_text(encoding="utf-8")
    )
    second_meta = json.loads(
        (save_dir / "模组A-重开团" / config_core.PROFILE_META_FILENAME).read_text(encoding="utf-8")
    )
    assert first_meta["name"] == "模组A-第一次"
    assert second_meta["name"] == "模组A-重开团"
    assert first_meta["created_at"] and second_meta["created_at"]

    # 档案 A 内落数据（R2+ 模块走同一路径助手），B 目录文件清单不变
    a_path = config_core.resolve_profile_path("模组A-第一次", "console", "session.json")
    a_path.parent.mkdir(parents=True, exist_ok=True)
    a_path.write_text('{"turn": 3}', encoding="utf-8")
    assert sorted(p.name for p in (save_dir / "模组A-重开团").iterdir()) == [
        config_core.PROFILE_META_FILENAME
    ]
    assert a_path.parent == save_dir / "模组A-第一次" / "console"


@pytest.mark.parametrize("bad_name", ["", "   ", "团/档案", "档案.", "x" * 51, "名字?"])
def test_create_profile_invalid_name_returns_422(client: TestClient, bad_name: str) -> None:
    """非法档案名 → 422 + PROFILE_NAME_INVALID。"""
    response = client.post("/api/system/profiles", json={"name": bad_name})
    assert response.status_code == 422
    assert response.json()["errorCode"] == "PROFILE_NAME_INVALID"


def test_create_profile_missing_name_returns_422(client: TestClient) -> None:
    """请求体缺字段（框架级 422）也映射到 PROFILE_NAME_INVALID。"""
    response = client.post("/api/system/profiles", json={})
    assert response.status_code == 422
    assert response.json()["errorCode"] == "PROFILE_NAME_INVALID"


@pytest.mark.parametrize(
    "duplicate",
    ["Longhoubaoguan", "longhoubaoguan", "LONGHOUBAOGUAN", "  Longhoubaoguan  "],
)
def test_create_duplicate_profile_returns_409(client: TestClient, duplicate: str) -> None:
    """重名（含大小写变体 / 首尾空格）→ 409 + PROFILE_EXISTS。"""
    assert client.post("/api/system/profiles", json={"name": "Longhoubaoguan"}).status_code == 200
    response = client.post("/api/system/profiles", json={"name": duplicate})
    assert response.status_code == 409
    assert response.json()["errorCode"] == "PROFILE_EXISTS"


def test_switch_active_profile_and_not_found(client: TestClient) -> None:
    """切换档案：成功写 activeProfile（大小写不敏感 → 规范名）；不存在 → 404。"""
    client.post("/api/system/profiles", json={"name": "Longhoubaoguan"})

    missing = client.post("/api/system/profiles/active", json={"name": "不存在的团"})
    assert missing.status_code == 404
    assert missing.json()["errorCode"] == "PROFILE_NOT_FOUND"

    switched = client.post("/api/system/profiles/active", json={"name": "longhoubaoguan"})
    assert switched.status_code == 200
    assert switched.json()["activeProfile"] == "Longhoubaoguan"
    assert (
        json.loads(config_core.get_config_path().read_text(encoding="utf-8"))["activeProfile"]
        == "Longhoubaoguan"
    )
    assert [
        (item["name"], item["isActive"]) for item in client.get("/api/system/profiles").json()
    ] == [("Longhoubaoguan", True)]


def test_health_endpoint_still_works(client: TestClient) -> None:
    """回归：R1 的 /api/health 不受影响（T-002 基线）。"""
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "curtain-backend",
        "version": "1.0.0",
    }


def test_corrupt_config_returns_unified_error_body(client: TestClient) -> None:
    """D1~D3 复盘 S7：config.json 损坏 → 500 + 顶层 ``{errorCode: CONFIG_INVALID}``。

    ⛔ 不得漏出框架默认的 ``{"detail": ...}`` 裸 500（前端 errors.ts 解析不到
    顶层 errorCode 会回落 HTTP_ERROR 裸状态码文案）。
    """
    config_core.get_config_path().write_text("{ 这不是合法的 JSON", encoding="utf-8")

    get_resp = client.get("/api/system/config")
    assert get_resp.status_code == 500
    body = get_resp.json()
    assert body["errorCode"] == "CONFIG_INVALID"
    assert isinstance(body["message"], str) and body["message"]
    assert "detail" not in body

    put_resp = client.put("/api/system/config", json={"archivePolicy": "never"})
    assert put_resp.status_code == 500
    assert put_resp.json()["errorCode"] == "CONFIG_INVALID"
