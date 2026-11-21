"""``config.generation`` 段测试（PRD v2.10「单次回复长度上限」；hermetic，零真实网络）。

覆盖口径：

- 默认 ``consoleMaxTokens`` 为 12,288，``npcMaxTokens`` 为 8,192；
- patch 三态：**省略 = 不变 / 显式 null = 不限制 / int = 覆盖**（用 ``model_fields_set``
  区分「省略」与「显式 null」，与 ``apiKey`` 的 null=清除 语义不同）；
- int 边界：``1`` / ``1_000_000`` 合法，``0`` / ``1_000_001`` 拒绝；
- 兼容：R1 / R2 时代落盘的 ``config.json`` 没有 ``generation`` 段 → 按默认补齐，
  ⛔ 不报错、⛔ 不迁移写盘（读操作零副作用）；
- 脱敏投影：``PublicAppConfig.generation`` 原样透出（无秘密字段）。
"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError
from fastapi.testclient import TestClient

from app.core import config as config_core

# 全文件共用独立数据目录（conftest 的 ``data_dir``）：⛔ 任何测试都不写 backend/.userdata/
pytestmark = pytest.mark.usefixtures("data_dir")


def _stored_config() -> dict[str, object]:
    """读磁盘上的 ``config.json``（断言「显式 null 真的落了盘」）。"""
    return json.loads(config_core.get_config_path().read_text(encoding="utf-8"))


def _patch(payload: dict[str, object]) -> config_core.AppConfig:
    """按 camelCase 契约走 patch 入口（与 API 层同一条路径）。"""
    return config_core.patch_config(config_core.AppConfigPatch.model_validate(payload))


def test_generation_defaults() -> None:
    """总控台与 NPC 分别读取自己的默认值，公开字段使用 camelCase。"""
    config = config_core.load_config()
    assert config.generation.console_max_tokens == 12_288
    assert config.generation.npc_max_tokens == 8192
    assert config.generation.model_dump(by_alias=True) == {
        "consoleMaxTokens": 12_288,
        "npcMaxTokens": 8192,
    }


def test_load_config_without_file_does_not_write_anything() -> None:
    """读操作零副作用：没有配置文件时 load_config 只返回默认值，⛔ 不落盘。"""
    assert not config_core.get_config_path().exists()
    config_core.load_config()
    assert not config_core.get_config_path().exists()


def test_patch_omitted_field_keeps_value() -> None:
    """省略 = 不变：只改 console 时 npc 保持；只改 archivePolicy 时两者都保持。"""
    _patch({"generation": {"consoleMaxTokens": 4096}})
    after_console = config_core.load_config().generation
    assert after_console.console_max_tokens == 4096
    assert after_console.npc_max_tokens == 8192  # 省略 → 不变

    _patch({"archivePolicy": "auto"})  # 完全不提 generation
    after_archive = config_core.load_config().generation
    assert after_archive.console_max_tokens == 4096
    assert after_archive.npc_max_tokens == 8192


def test_patch_explicit_null_means_unlimited() -> None:
    """显式 null = **不限制**（合法语义本身，⛔ 不是「回默认」也不是「清除」）。"""
    _patch({"generation": {"consoleMaxTokens": None}})
    config = config_core.load_config()
    assert config.generation.console_max_tokens is None
    assert config.generation.npc_max_tokens == 8192  # 另一个滑杆不受影响
    assert _stored_config()["generation"] == {
        "consoleMaxTokens": None,  # type: ignore[index]
        "npcMaxTokens": 8192,
    }


def test_patch_null_then_back_to_int() -> None:
    """不限制 → 再给具体值（覆盖方向自由）。"""
    _patch({"generation": {"npcMaxTokens": None}})
    assert config_core.load_config().generation.npc_max_tokens is None
    _patch({"generation": {"npcMaxTokens": 256}})
    assert config_core.load_config().generation.npc_max_tokens == 256


def test_patch_top_level_null_is_noop() -> None:
    """``generation: null``（整段传 null）= 不变（与 llm 段的整段 null 语义一致）。"""
    _patch({"generation": {"consoleMaxTokens": 512}})
    _patch({"generation": None})
    assert config_core.load_config().generation.console_max_tokens == 512


@pytest.mark.parametrize("value", [1, 256, 8192, 1_000_000])
def test_int_boundaries_accepted(value: int) -> None:
    """区间内（含两端）合法。"""
    _patch({"generation": {"consoleMaxTokens": value, "npcMaxTokens": value}})
    assert config_core.load_config().generation.console_max_tokens == value
    assert config_core.load_config().generation.npc_max_tokens == value


@pytest.mark.parametrize("value", [0, -1, 1_000_001, 999_999_999])
def test_int_out_of_range_rejected_at_model_level(value: int) -> None:
    """越界值被模型层拒绝（⛔ 不 clamp：长度上限是用户显式选择，静默改值会骗人）。"""
    with pytest.raises(ValidationError):
        config_core.AppConfigPatch.model_validate({"generation": {"consoleMaxTokens": value}})


@pytest.mark.parametrize("value", [0, 1_000_001])
def test_api_out_of_range_generation_returns_422_config_invalid(
    client: TestClient, value: int
) -> None:
    """API 层：越界 → 422 顶层 ``{errorCode: CONFIG_INVALID, message}``，且不落盘。"""
    response = client.put(
        "/api/system/config", json={"generation": {"consoleMaxTokens": value}}
    )
    assert response.status_code == 422
    body = response.json()
    assert set(body) == {"errorCode", "message"}
    assert body["errorCode"] == "CONFIG_INVALID"
    # 只给字段路径与合法区间（⛔ 不回显输入值本身）
    assert "consoleMaxTokens" in body["message"]
    assert "1~1000000" in body["message"]
    assert not config_core.get_config_path().exists()


def test_api_generation_roundtrip_int_and_null(client: TestClient) -> None:
    """API 三态：int 覆盖 / 显式 null = 不限制 / 省略 = 不变（响应即脱敏公开配置）。"""
    written = client.put(
        "/api/system/config", json={"generation": {"consoleMaxTokens": 2048}}
    )
    assert written.status_code == 200
    assert written.json()["generation"] == {"consoleMaxTokens": 2048, "npcMaxTokens": 8192}

    unlimited = client.put(
        "/api/system/config", json={"generation": {"npcMaxTokens": None}}
    ).json()
    assert unlimited["generation"] == {"consoleMaxTokens": 2048, "npcMaxTokens": None}

    untouched = client.put("/api/system/config", json={"archivePolicy": "never"}).json()
    assert untouched["generation"] == {"consoleMaxTokens": 2048, "npcMaxTokens": None}
    assert _stored_config()["generation"] == {  # type: ignore[index]
        "consoleMaxTokens": 2048,
        "npcMaxTokens": None,
    }


def test_api_get_config_exposes_generation_camel_case(client: TestClient) -> None:
    """``GET /api/system/config`` 原样透出 generation（无秘密字段，不脱敏也不隐藏）。"""
    body = client.get("/api/system/config").json()
    assert body["generation"] == {"consoleMaxTokens": 12_288, "npcMaxTokens": 8192}
    assert "console_max_tokens" not in body["generation"]


def test_legacy_config_without_generation_loads_defaults_without_rewriting() -> None:
    """R1 / R2 时代旧配置（无 generation 段）→ 读到默认值，⛔ 不报错、⛔ 不迁移写盘。"""
    legacy = {
        "llm": {
            "mode": "per_page",
            "global": {
                "baseUrl": "https://api.deepseek.com",
                "model": "deepseek-flash",
                "apiKey": None,
            },
            "pages": {"play": None, "prepare": None, "npc": None},
        },
        "archivePolicy": "never",
        "activeProfile": "旧团",
    }
    path = config_core.get_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(legacy, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    before = path.read_text(encoding="utf-8")

    loaded = config_core.load_config()

    assert loaded.generation.console_max_tokens == 12_288
    assert loaded.generation.npc_max_tokens == 8192
    assert loaded.archive_policy == "never"
    assert loaded.llm.mode == "per_page"
    assert path.read_text(encoding="utf-8") == before  # 逐字节未变（零迁移）
    assert "generation" not in before


def test_existing_settings_are_kept_on_upgrade(client: TestClient) -> None:
    path = config_core.get_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    previous = '{"archivePolicy":"ask","generation":{"consoleMaxTokens":8192,"npcMaxTokens":null},"memoryPointsEnabled":true,"npcPortraitStyle":"oil"}'
    path.write_text(previous, encoding="utf-8")

    result = client.get("/api/system/config").json()

    assert result["archivePolicy"] == "ask"
    assert result["generation"] == {"consoleMaxTokens": 8192, "npcMaxTokens": None}
    assert result["memoryPointsEnabled"] is True and result["npcPortraitStyle"] == "oil"
    assert path.read_text(encoding="utf-8") == previous


def test_legacy_config_generation_patch_keeps_other_sections() -> None:
    """旧配置上打 generation patch：其余段原样保留（合并而非重建）。"""
    legacy = {"archivePolicy": "auto", "activeProfile": None}
    path = config_core.get_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")

    _patch({"generation": {"consoleMaxTokens": None}})

    stored = _stored_config()
    assert stored["archivePolicy"] == "auto"
    assert stored["generation"] == {"consoleMaxTokens": None, "npcMaxTokens": 8192}


def test_public_projection_copies_generation_not_shares_instance() -> None:
    """公开投影给的是副本：改公开模型不会回写私有配置（脱敏边界同样适用于无秘密字段）。"""
    config = config_core.load_config()
    public = config_core.PublicAppConfig.from_private(config)
    public.generation.console_max_tokens = 256
    assert config.generation.console_max_tokens == 12_288
