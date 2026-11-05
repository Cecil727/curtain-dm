"""D5R1：全局预设 NPC 库 core 层。

覆盖（A5~A7 的 core 侧）：种子三组语义与叠甲文案 / 首建库幂等与「不补种」/
chara_card_v2 校验分支 / 立绘白名单与双向体积门 / 删除连带删立绘 / 两处原子写失败
不破坏旧文件 / 索引损坏与随包 seed 缺失的显式报错。全 hermetic（``data_dir`` fixture）。
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import pytest

from app.core import fsatomic
from app.core.presets import library as preset_library


def _card(**data: Any) -> str:
    """合成一份 chara_card_v2 文本（假数据，⛔ 不含 token 样式字面量）。"""
    return json.dumps({"spec": "chara_card_v2", "data": data}, ensure_ascii=False)


def _b64(payload: bytes) -> str:
    return base64.b64encode(payload).decode("ascii")


def _png(size: int = 8) -> bytes:
    """最小 PNG 头 + 填充（⛔ 不是真图，仅用于字节往返断言）。"""
    return b"\x89PNG\r\n\x1a\n" + b"\x00" * size


def _counts(library: preset_library.PresetLibrary) -> list[int]:
    return [len(group.characters) for group in library.groups]


# ---------------------------------------------------------------------------
# A5 种子语义 / 幂等 / 不补种
# ---------------------------------------------------------------------------


def test_first_load_seeds_three_groups(data_dir: Path) -> None:
    """首次 load：三组 13+5+0、社区声明、完整角色卡、全局数据不进 save/。"""
    library = preset_library.load_library()

    assert [group.id for group in library.groups] == ["community", "races", "custom"]
    assert _counts(library) == [13, 5, 0]
    assert library.initialized_at

    community = library.group("community")
    assert community.title == "经典传奇人物"
    assert community.disclaimer is not None
    assert "来自中文 DND 社区自发创作的二创设定" in community.disclaimer
    assert "非威世智官方设定" in community.disclaimer
    assert all(character.card["character_version"] == "1.0.0" for character in community.characters)

    assert preset_library.load_library().group("races").title == "经典种族预设"
    assert preset_library.load_library().group("custom").characters == []

    every = [character for group in library.groups for character in group.characters]
    assert len(every) == 18
    assert all(character.builtin and character.source == preset_library.SOURCE_SEED for character in every)
    assert all(character.portrait is not None for character in community.characters)
    assert all(character.portrait is None for character in library.group("races").characters)

    assert preset_library.get_library_path().is_file()
    assert not preset_library.get_presets_dir().joinpath("..", "save").exists()


def test_second_load_does_not_reseed(data_dir: Path) -> None:
    """建库后 ⛔ 不再补种：删掉的人物第二次 load 不复活。"""
    preset_library.load_library()
    preset_library.delete_character("race-human")
    preset_library.delete_character("legendary-volo")

    reloaded = preset_library.load_library()
    assert _counts(reloaded) == [12, 4, 0]
    assert reloaded.find_character("race-human") is None
    assert reloaded.find_character("legendary-volo") is None
    assert preset_library.load_library().group("custom").characters == []


def test_deleted_character_stays_deleted_after_restart(data_dir: Path) -> None:
    """模拟重启：直接重读磁盘索引，删除永久生效。"""
    preset_library.load_library()
    preset_library.delete_character("race-elf")

    raw = json.loads(preset_library.get_library_path().read_text(encoding="utf-8"))
    stored = preset_library.PresetLibrary.model_validate(raw)
    assert stored.find_character("race-elf") is None
    assert _counts(stored) == [13, 4, 0]


def test_builtin_seed_character_is_deletable(data_dir: Path) -> None:
    """PRD §7.3：逐人物删除不限组，内置占位人物同样可删。"""
    preset_library.load_library()
    preset_library.delete_character("legendary-durnan")
    library = preset_library.load_library()
    assert _counts(library) == [12, 5, 0]
    assert library.find_character("legendary-durnan") is None


# ---------------------------------------------------------------------------
# A6 chara_card_v2 校验分支
# ---------------------------------------------------------------------------


def test_import_character_keeps_common_fields_only(data_dir: Path) -> None:
    """合法 v2 → 自定义组；常用字段原样保留，未知字段丢弃，name 去首尾空格。"""
    content = json.dumps(
        {
            "spec": "chara_card_v2",
            "data": {
                "name": "  彩蛋人物  ",
                "description": "描述",
                "personality": "性格",
                "scenario": "场景",
                "first_mes": "开场",
                "mes_example": "示例",
                "creator_notes": "作者注",
                "system_prompt": "系统提示",
                "post_history_instructions": "后置指令",
                "alternate_greetings": ["替补开场"],
                "tags": ["彩蛋", "自建"],
                "creator": "测试者",
                "character_version": "1.2",
                "unknown_field": "丢弃",
            },
        },
        ensure_ascii=False,
    )

    character = preset_library.import_character(content)

    assert character.group == preset_library.GROUP_CUSTOM
    assert character.builtin is False
    assert character.source == preset_library.SOURCE_IMPORT
    assert character.imported_at
    assert character.portrait is None
    assert preset_library.CHARACTER_ID_PATTERN.fullmatch(character.id)
    assert character.name == "彩蛋人物"
    assert set(character.card) == {
        "name",
        "description",
        "personality",
        "scenario",
        "first_mes",
        "mes_example",
        "creator_notes",
        "system_prompt",
        "post_history_instructions",
        "alternate_greetings",
        "tags",
        "creator",
        "character_version",
    }
    assert character.card["alternate_greetings"] == ["替补开场"]
    assert preset_library.load_library().group("custom").characters == [character]


def test_import_drops_non_string_list_fields(data_dir: Path) -> None:
    """列表字段含非字符串项 → 整字段丢弃（⛔ 不猜、不强行转换）。"""
    character = preset_library.import_character(_card(name="列表脏数据", tags=["ok", 1]))
    assert "tags" not in character.card


@pytest.mark.parametrize(
    "content",
    [
        "{ not json",
        "[]",
        json.dumps({"spec": "chara_card_v2"}),
        json.dumps({"spec": "chara_card_v1", "data": {"name": "旧版"}}),
        json.dumps({"spec": "chara_card_v2", "data": []}),
        json.dumps({"spec": "chara_card_v2", "data": {}}),
        json.dumps({"spec": "chara_card_v2", "data": {"name": ""}}),
        json.dumps({"spec": "chara_card_v2", "data": {"name": "   "}}),
        json.dumps({"spec": "chara_card_v2", "data": {"name": 42}}),
        "",
    ],
)
def test_import_invalid_branches(data_dir: Path, content: str) -> None:
    """JSON 损坏 / spec 不符 / name 空或非字符串 → PresetInvalidError（⛔ 不落盘）。"""
    with pytest.raises(preset_library.PresetInvalidError):
        preset_library.import_character(content)
    assert preset_library.load_library().group("custom").characters == []


def test_import_rejects_oversized_json(data_dir: Path) -> None:
    """JSON 超过 1MB → PresetInvalidError（⛔ 不静默截断）。"""
    oversized = _card(name="超限", description="d" * preset_library.MAX_JSON_BYTES)
    with pytest.raises(preset_library.PresetInvalidError):
        preset_library.import_character(oversized)


# ---------------------------------------------------------------------------
# A7 立绘（白名单 / 双向体积门 / 连带删除）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mime_type,ext", sorted(preset_library.MIME_TO_EXT.items()))
def test_portrait_roundtrip_per_whitelisted_mime(
    data_dir: Path, mime_type: str, ext: str
) -> None:
    """三种白名单 mime 均能落盘 / 读回，且扩展名按 mime 派生。"""
    character = preset_library.import_character(_card(name="立绘往返"))
    payload = _png(16)

    updated = preset_library.set_portrait(character.id, _b64(payload), mime_type)

    assert updated.portrait is not None
    assert updated.portrait.ext == ext
    assert updated.portrait.mime_type == mime_type
    assert preset_library.get_portrait_path(character.id, ext).read_bytes() == payload
    data, read_mime = preset_library.read_portrait(character.id)
    assert (data, read_mime) == (payload, mime_type)


def test_set_portrait_replaces_old_format_file(data_dir: Path) -> None:
    """换格式上传：旧扩展名立绘被清掉，磁盘上只留一份。"""
    character = preset_library.import_character(_card(name="换格式"))
    preset_library.set_portrait(character.id, _b64(_png(8)), "image/png")
    preset_library.set_portrait(character.id, _b64(_png(12)), "image/webp")

    files = sorted(path.name for path in preset_library.get_portraits_dir().glob(f"{character.id}.*"))
    assert files == [f"{character.id}.webp"]
    assert preset_library.load_library().find_character(character.id).portrait.ext == "webp"


@pytest.mark.parametrize("image_base64,mime_type", [("!!!", "image/png"), ("", "image/png")])
def test_decode_portrait_rejects_bad_base64(data_dir: Path, image_base64: str, mime_type: str) -> None:
    """base64 非法 / 空内容 → PresetInvalidError。"""
    with pytest.raises(preset_library.PresetInvalidError):
        preset_library.decode_portrait(image_base64, mime_type)


@pytest.mark.parametrize("mime_type", ["image/gif", "image/bmp", "text/plain", "image/PNG"])
def test_decode_portrait_rejects_mime_outside_whitelist(data_dir: Path, mime_type: str) -> None:
    """mimeType 非白名单（含大小写变体）→ PresetInvalidError。"""
    with pytest.raises(preset_library.PresetInvalidError):
        preset_library.decode_portrait(_b64(_png(4)), mime_type)


def test_decode_portrait_enforces_decoded_size_limit(data_dir: Path) -> None:
    """解码后 >5MB → 拒绝；恰好 5MB → 放行（边界不误杀）。"""
    exact = _b64(b"\x00" * preset_library.MAX_PORTRAIT_BYTES)
    assert len(preset_library.decode_portrait(exact, "image/jpeg")) == preset_library.MAX_PORTRAIT_BYTES

    oversized = _b64(b"\x00" * (preset_library.MAX_PORTRAIT_BYTES + 1))
    with pytest.raises(preset_library.PresetInvalidError):
        preset_library.decode_portrait(oversized, "image/jpeg")


def test_upload_portrait_to_unknown_character_is_not_found(data_dir: Path) -> None:
    """人物不存在 → PresetNotFoundError（校验通过后才查存在性）。"""
    preset_library.load_library()
    with pytest.raises(preset_library.PresetNotFoundError):
        preset_library.set_portrait("no-such-id", _b64(_png(4)), "image/png")


def test_read_portrait_without_portrait_is_not_found(data_dir: Path) -> None:
    """无立绘（含 seed 人物）→ PresetNotFoundError。"""
    preset_library.load_library()
    with pytest.raises(preset_library.PresetNotFoundError):
        preset_library.read_portrait("race-human")


def test_get_portrait_path_rejects_traversal(data_dir: Path) -> None:
    """路径穿越形态的 id / 非白名单扩展名 → PresetNotFoundError（⛔ 不出目录）。"""
    for character_id in ("../evil", "a/../../b", "with.dot", ""):
        with pytest.raises(preset_library.PresetNotFoundError):
            preset_library.get_portrait_path(character_id, "png")
    with pytest.raises(preset_library.PresetNotFoundError):
        preset_library.get_portrait_path("race-human", "svg")


def test_delete_character_removes_portrait_file(data_dir: Path) -> None:
    """删除人物连带删除立绘文件；再次删除 → PresetNotFoundError。"""
    character = preset_library.import_character(_card(name="连带删除"))
    preset_library.set_portrait(character.id, _b64(_png(8)), "image/png")
    portrait_path = preset_library.get_portrait_path(character.id, "png")
    assert portrait_path.is_file()

    preset_library.delete_character(character.id)

    assert not portrait_path.exists()
    assert list(preset_library.get_portraits_dir().glob(f"{character.id}.*")) == []
    assert len(list(preset_library.get_portraits_dir().iterdir())) == 13
    with pytest.raises(preset_library.PresetNotFoundError):
        preset_library.delete_character(character.id)


# ---------------------------------------------------------------------------
# 原子写 / 索引损坏 / 随包 seed 缺失
# ---------------------------------------------------------------------------


def test_library_atomic_write_failure_keeps_old_index(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """索引原子写失败：旧 library.json 原样保留，且不残留临时文件。"""
    preset_library.load_library()
    path = preset_library.get_library_path()
    before = path.read_text(encoding="utf-8")

    def _boom(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr(fsatomic.os, "replace", _boom)
    with pytest.raises(OSError):
        preset_library.import_character(_card(name="原子写彩蛋"))

    assert path.read_text(encoding="utf-8") == before
    assert sorted(item.name for item in preset_library.get_presets_dir().iterdir()) == [
        preset_library.LIBRARY_FILENAME, preset_library.PORTRAITS_DIRNAME
    ]


def test_portrait_atomic_write_failure_keeps_old_file(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """立绘原子写失败：旧立绘与索引指针都保持原样。"""
    character = preset_library.import_character(_card(name="立绘原子写"))
    first = _png(8)
    preset_library.set_portrait(character.id, _b64(first), "image/png")
    portrait_path = preset_library.get_portrait_path(character.id, "png")

    def _boom(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr(fsatomic.os, "replace", _boom)
    with pytest.raises(OSError):
        preset_library.set_portrait(character.id, _b64(_png(32)), "image/png")

    assert portrait_path.read_bytes() == first
    stored = preset_library.load_library().find_character(character.id)
    assert stored is not None and stored.portrait is not None
    assert stored.portrait.ext == "png"


@pytest.mark.parametrize(
    "text",
    ["{ not json", "[]", json.dumps({"version": 1, "groups": []})],
)
def test_corrupt_index_raises_library_corrupt(data_dir: Path, text: str) -> None:
    """索引损坏 → PresetLibraryCorruptError（api 层复用 CONFIG_INVALID 500）。"""
    path = preset_library.get_library_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    with pytest.raises(preset_library.PresetLibraryCorruptError):
        preset_library.load_library()


def test_missing_seed_is_reported(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """随包 seed 缺失 → PresetLibraryCorruptError（⛔ 不静默建空库）。"""
    monkeypatch.setattr(preset_library, "get_seed_path", lambda: data_dir / "nope.json")
    with pytest.raises(preset_library.PresetLibraryCorruptError):
        preset_library.load_library()


def test_summarize_description_truncates_long_text() -> None:
    """摘要：折行压平、超长截断（全文仍留在 card 里）。"""
    assert preset_library.summarize_description("  多  行\n文本  ") == "多 行 文本"
    long_text = "字" * (preset_library.DESCRIPTION_SUMMARY_CHARS + 10)
    summary = preset_library.summarize_description(long_text)
    assert len(summary) == preset_library.DESCRIPTION_SUMMARY_CHARS + 1
    assert summary.endswith("\u2026")


def test_load_library_is_idempotent_under_repeat(data_dir: Path) -> None:
    """重复 load 不改变已建库内容（幂等；并发安全依赖原子替换 + 锁）。"""
    first = preset_library.load_library()
    for _ in range(3):
        assert preset_library.load_library().model_dump() == first.model_dump()
