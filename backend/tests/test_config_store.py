"""core 层（``app.core.config``）单测：持久化 / 路径解析 / 模组档案制。

⛔ 本文件不碰 HTTP：HTTP 行为在 ``test_api_system.py``。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from app.core import config as config_core

# ⛔ 非真实凭据（测试专用假值）：即使出现在断言输出里也不构成泄露。
DUMMY_KEY = "sk-dummy-not-a-real-credential-0001"
OTHER_KEY = "sk-dummy-not-a-real-credential-0002"


def _set_global_key(key: str | None) -> None:
    """经 patch 接口写全局端点 Key（core 层唯一写入口）。"""
    config_core.patch_config(
        config_core.AppConfigPatch(
            llm=config_core.LlmConfigPatch(
                global_=config_core.LlmEndpointPatch(api_key=key)
            )
        )
    )


def test_data_dir_resolution_chain(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """注入优先：环境变量命中时一切路径都在该目录下。"""
    assert config_core.get_data_dir() == data_dir
    assert config_core.get_config_path() == data_dir / config_core.CONFIG_FILENAME
    assert config_core.get_save_dir() == data_dir / config_core.SAVE_DIRNAME

    monkeypatch.delenv(config_core.DATA_DIR_ENV_VAR, raising=False)
    assert config_core.get_data_dir() == config_core.DEFAULT_DATA_DIR
    assert config_core.get_data_dir().name == ".userdata"
    # 解析零副作用：把默认目录指向必然不存在的路径，断言解析后仍不存在。
    # ⛔ 不断言真实 backend/.userdata 不存在——dev 机上跑过 dev 形态（Rust 壳未注入
    # CURTAIN_DATA_DIR 时的兜底目录 + R4 lifespan 迁移）就会合法留痕，那是运行时
    # 数据（已 gitignore），不是仓库污染；测试只对「解析本身不建目录」负责。
    pristine = data_dir.parent / "pristine-default-probe"
    monkeypatch.setattr(config_core, "DEFAULT_DATA_DIR", pristine)
    assert config_core.get_data_dir() == pristine
    assert not pristine.exists()


def test_defaults_are_deepseek_and_ask(data_dir: Path) -> None:
    """未配置时的默认口径：DeepSeek / deepseek-flash / 无 Key / 归档策略 ask。"""
    config = config_core.load_config()
    assert config.llm.mode == "global"
    assert config.llm.global_.base_url == config_core.DEFAULT_BASE_URL == "https://api.deepseek.com"
    assert config.llm.global_.model == config_core.DEFAULT_MODEL == "deepseek-flash"
    assert config.llm.global_.api_key is None
    assert config.llm.pages == {"play": None, "prepare": None, "npc": None}
    assert config.archive_policy == "ask"
    assert config.active_profile is None
    # 读配置零副作用：不落盘
    assert not config_core.get_config_path().exists()


def test_patch_persists_immediately_and_atomically(data_dir: Path) -> None:
    """变更立即落盘 + 原子写（目录里不留临时文件）+ camelCase 磁盘形态。"""
    _set_global_key(DUMMY_KEY)
    config_core.patch_config(config_core.AppConfigPatch(archive_policy="auto"))

    config_path = config_core.get_config_path()
    assert config_path.is_file()
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    assert raw["llm"]["mode"] == "global"
    assert raw["llm"]["global"]["apiKey"] == DUMMY_KEY  # 磁盘允许明文（唯一允许的落点）
    assert raw["llm"]["pages"] == {"play": None, "prepare": None, "npc": None}
    assert raw["archivePolicy"] == "auto"
    assert raw["activeProfile"] is None

    leftovers = sorted(p.name for p in config_path.parent.iterdir())
    assert leftovers == [config_core.CONFIG_FILENAME]

    reloaded = config_core.load_config()
    assert reloaded.llm.global_.api_key == DUMMY_KEY
    assert reloaded.archive_policy == "auto"


def test_public_config_replaces_key_with_boolean(data_dir: Path) -> None:
    """脱敏投影：``apiKey`` → ``hasApiKey``，明文在任何公开序列化里都不存在。"""
    assert config_core.get_public_config().llm.global_.has_api_key is False

    _set_global_key(DUMMY_KEY)
    public = config_core.get_public_config()
    assert public.llm.global_.has_api_key is True
    assert "api_key" not in public.model_dump()
    assert DUMMY_KEY not in public.model_dump_json()

    _set_global_key(None)
    assert config_core.get_public_config().llm.global_.has_api_key is False


def test_api_key_three_state_semantics(data_dir: Path) -> None:
    """省略=不变 / null=清除 / 非空=覆盖（核心语义在 core 层验证一遍）。"""
    _set_global_key(DUMMY_KEY)

    # 省略 apiKey：只改 model，Key 保持不变
    config_core.patch_config(
        config_core.AppConfigPatch(
            llm=config_core.LlmConfigPatch(global_=config_core.LlmEndpointPatch(model="deepseek-chat"))
        )
    )
    config = config_core.load_config()
    assert config.llm.global_.api_key == DUMMY_KEY
    assert config.llm.global_.model == "deepseek-chat"

    # null 清除
    _set_global_key(None)
    assert config_core.load_config().llm.global_.api_key is None

    # 非空覆盖；空串等价于清除
    _set_global_key(OTHER_KEY)
    assert config_core.load_config().llm.global_.api_key == OTHER_KEY
    _set_global_key("")
    assert config_core.load_config().llm.global_.api_key is None


def test_pages_partial_update_and_no_silent_fallback(data_dir: Path) -> None:
    """分页面模式：页面配置独立；未配置的页面返回 None（⛔ 不回退全局）。"""
    config_core.patch_config(
        config_core.AppConfigPatch(
            llm=config_core.LlmConfigPatch(
                mode="per_page",
                pages={"prepare": config_core.LlmEndpointPatch(model="deepseek-chat")},
            )
        )
    )
    config = config_core.load_config()
    assert config.llm.global_.model == "deepseek-flash"  # 全局不动
    prepare = config.llm.pages["prepare"]
    assert prepare is not None
    assert prepare.model == "deepseek-chat"
    assert config.llm.pages["play"] is None

    # 新页面以全局端点配置为初值（避免半配置）
    assert prepare.base_url == config.llm.global_.base_url

    resolved_prepare = config_core.resolve_endpoint_config("prepare")
    assert resolved_prepare is not None and resolved_prepare.model == "deepseek-chat"
    assert config_core.resolve_endpoint_config("play") is None  # ⛔ 不静默回退全局

    config_core.patch_config(
        config_core.AppConfigPatch(llm=config_core.LlmConfigPatch(mode="global"))
    )
    assert config_core.resolve_endpoint_config("play") is not None

    # 清空某页配置
    config_core.patch_config(
        config_core.AppConfigPatch(llm=config_core.LlmConfigPatch(pages={"prepare": None}))
    )
    assert config_core.load_config().llm.pages["prepare"] is None


@pytest.mark.parametrize("bad_page", ["unknown", "combat", ""])
def test_unknown_page_rejected(data_dir: Path, bad_page: str) -> None:
    """第一期仅 play / prepare：未知页面键直接拒绝（⛔ 不静默丢弃）。"""
    with pytest.raises(Exception):
        config_core.patch_config(
            config_core.AppConfigPatch(
                llm=config_core.LlmConfigPatch(pages={bad_page: None})
            )
        )


def test_missing_page_keys_are_filled(data_dir: Path) -> None:
    """手改配置缺页面键时，公开契约仍稳定给出 play / prepare 两键（值 None = 未配置）。"""
    config_path = config_core.get_config_path()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(
        json.dumps(
            {
                "llm": {
                    "mode": "per_page",
                    "pages": {
                        "play": {
                            "baseUrl": "https://api.deepseek.com",
                            "model": "deepseek-flash",
                        }
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    config = config_core.load_config()
    assert set(config.llm.pages) == set(config_core.PAGE_NAMES)
    assert config.llm.pages["prepare"] is None
    assert config_core.resolve_endpoint_config("prepare") is None  # ⛔ 不静默回退


def test_corrupt_config_raises_without_echoing_input(data_dir: Path) -> None:
    """损坏配置：报错但不回显文件内容（⛔ 异常消息不许带任何输入值）。"""
    config_path = config_core.get_config_path()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(
        json.dumps({"llm": {"global": {"apiKey": 20250101}}}), encoding="utf-8"
    )
    with pytest.raises(config_core.ConfigCorruptError) as excinfo:
        config_core.load_config()
    assert "20250101" not in str(excinfo.value)


@pytest.mark.parametrize(
    "bad_name",
    ["", "   ", "a" * 51, "团/档案", "团:2024", '引号"团', "名字?", "档案.", ".."],
)
def test_invalid_profile_names(bad_name: str) -> None:
    """非法档案名一律拒绝（空 / 超长 / Windows 非法字符 / 纯点号结尾）。"""
    with pytest.raises(config_core.ProfileNameInvalidError):
        config_core.validate_profile_name(bad_name)


def test_valid_profile_name_is_normalized() -> None:
    """合法档案名去首尾空格后返回（长度按去空格后计）。"""
    assert config_core.validate_profile_name("  龙后宝冠  ") == "龙后宝冠"
    assert config_core.validate_profile_name("a" * 50) == "a" * 50
    assert config_core.validate_profile_name("Curtain Campaign 2026") == "Curtain Campaign 2026"


def test_profiles_are_isolated_and_listed_in_order(data_dir: Path) -> None:
    """两个档案互不干扰（同一模组多档案并存），并按 created_at 排序。"""
    first = config_core.create_profile("模组A-第一次")
    second = config_core.create_profile("模组A-重开团")
    assert first.name == "模组A-第一次"
    assert second.created_at >= first.created_at
    assert config_core.load_config().active_profile is None  # 建档不等于激活

    save_dir = config_core.get_save_dir()
    assert sorted(p.name for p in save_dir.iterdir()) == ["模组A-第一次", "模组A-重开团"]

    listed = config_core.list_profiles()
    assert [info.name for info in listed] == ["模组A-第一次", "模组A-重开团"]
    assert all(info.is_active is False for info in listed)
    for info in listed:
        assert datetime.fromisoformat(info.created_at).tzinfo is not None

    # 往 A 档案里写数据，B 档案纹丝不动
    a_session = config_core.resolve_profile_path(first.name, "session.json")
    a_session.write_text('{"turn": 1}', encoding="utf-8")
    b_files = sorted(p.name for p in (save_dir / second.name).iterdir())
    assert b_files == [config_core.PROFILE_META_FILENAME]
    assert a_session.parent == save_dir / first.name
    assert a_session.parent != save_dir / second.name


def test_duplicate_profile_name_is_case_insensitive(data_dir: Path) -> None:
    """重名按大小写不敏感判重（Windows 文件系统不区分大小写）。"""
    config_core.create_profile("Curtain Campaign")
    with pytest.raises(config_core.ProfileExistsError):
        config_core.create_profile("curtain campaign")
    with pytest.raises(config_core.ProfileExistsError):
        config_core.create_profile("  Curtain Campaign  ")


def test_set_active_profile_uses_canonical_name(data_dir: Path) -> None:
    """切换档案写入 meta 里的规范名字，并立即落盘。"""
    config_core.create_profile("龙后宝冠")
    updated = config_core.set_active_profile("龙后宝冠")
    assert updated.active_profile == "龙后宝冠"
    assert json.loads(config_core.get_config_path().read_text(encoding="utf-8"))[
        "activeProfile"
    ] == "龙后宝冠"
    assert [info.is_active for info in config_core.list_profiles()] == [True]

    with pytest.raises(config_core.ProfileNotFoundError):
        config_core.set_active_profile("不存在的团")


def test_unregistered_directory_is_not_a_profile(data_dir: Path) -> None:
    """save/ 下没有 meta.json（或 meta 损坏）的目录不算档案（用户手放的东西不误认）。"""
    save_dir = config_core.get_save_dir()
    stray = save_dir / "手工放的文件夹"
    stray.mkdir(parents=True)
    (stray / "note.txt").write_text("user data", encoding="utf-8")
    broken = save_dir / "损坏的档案"
    broken.mkdir(parents=True)
    (broken / config_core.PROFILE_META_FILENAME).write_text("{not json", encoding="utf-8")

    assert config_core.list_profiles() == []
    with pytest.raises(config_core.ProfileExistsError):
        config_core.create_profile("手工放的文件夹")  # 目录已占用 → 不覆盖用户数据


@pytest.mark.parametrize("parts", [("..",), ("a/b",), ("a\\b",), ("C:",), ("",)])
def test_resolve_profile_path_rejects_traversal(data_dir: Path, parts: tuple[str, ...]) -> None:
    """档案内路径解析必须留在 save/ 内（防路径穿越 / 盘符逃逸）。"""
    config_core.create_profile("模组A")
    with pytest.raises(config_core.ProfileNameInvalidError):
        config_core.resolve_profile_path("模组A", *parts)


def test_resolve_profile_path_rejects_illegal_profile_name(data_dir: Path) -> None:
    """档案名本身非法时也拒绝解析（同一条入口守两道）。"""
    with pytest.raises(config_core.ProfileNameInvalidError):
        config_core.resolve_profile_path("../逃出去", "session.json")

# D6R1.5 reasoning tri-state persistence.
@pytest.mark.parametrize("page", ["global", "play", "prepare"])
@pytest.mark.parametrize("field,value", [
    ("baseUrl", "https://api.deepseek.com/v1"), ("model", "new-model"),
    ("apiKey", "fake-" + "new-credential"),
])
def test_reasoning_reset_by_identity_fields(data_dir, page, field, value):
    initial = {"reasoningModel": True}
    llm = {"global": initial} if page == "global" else {"pages": {page: initial}}
    config_core.patch_config(config_core.AppConfigPatch.model_validate({"llm": llm}))
    change = {field: value, "reasoningModel": True}
    llm = {"global": change} if page == "global" else {"pages": {page: change}}
    updated = config_core.patch_config(config_core.AppConfigPatch.model_validate({"llm": llm}))
    endpoint = updated.llm.global_ if page == "global" else updated.llm.pages[page]
    assert endpoint.reasoning_model is None

def test_reasoning_default_old_json_and_unrelated_patch(data_dir):
    path = config_core.get_config_path()
    path.write_text('{"llm":{"global":{"baseUrl":"https://api.deepseek.com","model":"deepseek-flash","apiKey":null}}}', encoding="utf-8")
    assert config_core.load_config().llm.global_.reasoning_model is None
    config_core.patch_config(config_core.AppConfigPatch.model_validate({
        "llm": {"global": {"reasoningModel": True}},
    }))
    config_core.patch_config(config_core.AppConfigPatch.model_validate({
        "generation": {"npcMaxTokens": 2048}, "archivePolicy": "auto", "llm": {"mode": "per_page"},
    }))
    assert config_core.load_config().llm.global_.reasoning_model is True
    public = config_core.get_public_config().model_dump(by_alias=True)
    assert public["llm"]["global"]["reasoningModel"] is True

@pytest.mark.parametrize("mode,page", [("global", "prepare"), ("per_page", "prepare"), ("per_page", "global")])
@pytest.mark.parametrize("value", [True, False, None])
def test_set_reasoning_model_atomic_readback(data_dir, monkeypatch, mode, page, value):
    config_core.patch_config(config_core.AppConfigPatch.model_validate({
        "llm": {"mode": mode, "pages": {"prepare": {"model": "page-model"}}},
    }))
    endpoint = (config_core.load_config().llm.global_ if page == "global"
                else config_core.resolve_endpoint_config(page))
    writes = []
    original = config_core._atomic_write_text
    def record(path, text):
        writes.append(path)
        original(path, text)
    monkeypatch.setattr(config_core, "_atomic_write_text", record)
    assert config_core.set_reasoning_model(page, value, endpoint=endpoint) is True
    assert writes == [config_core.get_config_path()]
    readback = (config_core.load_config().llm.global_ if page == "global"
                else config_core.resolve_endpoint_config(page))
    assert readback.reasoning_model is value
    public = config_core.get_public_config()
    target = public.llm.global_ if page == "global" or mode == "global" else public.llm.pages[page]
    assert target.model_dump(by_alias=True)["reasoningModel"] is value

def test_stale_reasoning_result_does_not_overwrite_config(data_dir):
    endpoint = config_core.load_config().llm.global_
    config_core.patch_config(config_core.AppConfigPatch.model_validate({
        "llm": {"global": {"model": "replacement"}},
    }))
    before = config_core.get_config_path().read_bytes()
    assert config_core.set_reasoning_model("global", True, endpoint=endpoint) is False
    assert config_core.get_config_path().read_bytes() == before
