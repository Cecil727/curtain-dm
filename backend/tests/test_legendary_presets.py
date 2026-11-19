"""真实传奇卡包的端到端读取，以及旧库一次性升级的数据保护回归。"""

import base64
import hashlib
import json
from pathlib import Path

import pytest

from app.core.npc_chat import extract_persona
from app.core.presets import library as presets


def legacy_library() -> presets.PresetLibrary:
    seed = presets._read_seed_library()
    baseline = json.loads(presets.get_seed_path().with_name("legacy-community-v0.json").read_text(encoding="utf-8"))
    seed.group("community").characters = [presets.PresetCharacter.model_validate(row) for row in baseline]
    seed.builtin_revision = 0
    seed.initialized_at = "2026-10-01T00:00:00Z"
    return seed


def test_all_shipped_cards_and_portraits_are_readable(client, data_dir):
    """13 张完整 JSON 与种子一致；真实 HTTP 返回对应 WebP，演出字段进入人格提取。"""
    groups = client.get("/api/presets/library").json()["groups"]
    characters = groups[0]["characters"]
    assert len(characters) == 13 and all(row["hasPortrait"] for row in characters)
    seed_dir = presets.get_seed_path().parent
    official = {path.stem: path for path in (seed_dir / "official-portraits").iterdir()}
    manifest = json.loads((seed_dir / "manifest.json").read_text(encoding="utf-8"))
    library = presets.load_library()
    for entry in manifest["characters"]:
        character = library.find_character(entry["id"])
        card_bytes = (seed_dir / "cards" / f"{entry['id']}.json").read_bytes()
        assert hashlib.sha256(card_bytes).hexdigest() == entry["cardSha256"]
        assert character.card == presets.parse_chara_card_v2(card_bytes.decode("utf-8"))
        persona = extract_persona(character.card)
        for field in ("personality", "system_prompt", "post_history_instructions"):
            assert character.card[field] in persona
        url = f"/api/presets/{character.id}/portrait"
        response = client.get(url, params={"style": "oil"})
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/webp"
        assert response.content[:4] == b"RIFF" and response.content[8:12] == b"WEBP"
        assert hashlib.sha256(response.content).hexdigest() == entry["portraitSha256"]
        assert client.get(url).content == response.content
        official_image = client.get(url, params={"style": "official"})
        official_path = official[character.id]
        assert official_image.status_code == 200
        assert official_image.content == official_path.read_bytes()
        assert official_image.headers["content-type"] == (
            "image/webp" if official_path.suffix == ".webp" else "image/jpeg"
        )
    assert not (data_dir / "save").exists()


def test_legacy_upgrade_preserves_custom_changes_and_deletions(data_dir):
    library = legacy_library()
    # 一位改过肖像的占位保留；另一位原样占位退役。精灵已删除不补回。
    modified = library.find_character("community-2")
    modified.portrait = presets.PresetPortrait(ext="png", mime_type="image/png", updated_at="old")
    image = b"existing user portrait"
    image_path = presets.get_portrait_path(modified.id, "png")
    image_path.parent.mkdir(parents=True)
    image_path.write_bytes(image)
    library.group("races").characters = [row for row in library.group("races").characters if row.id != "race-elf"]
    custom = presets.PresetCharacter(id="custom-kept", name="用户人物", group="custom", source="import", card={"name": "用户人物"})
    library.group("custom").characters.append(custom)
    presets._write_library(library)
    upgraded = presets.load_library()
    assert upgraded.initialized_at == library.initialized_at
    assert upgraded.builtin_revision == presets.BUILTIN_REVISION
    assert upgraded.find_character("community-1") is None
    assert upgraded.find_character("community-2") == modified
    assert upgraded.find_character("custom-kept") == custom
    assert upgraded.find_character("race-elf") is None
    assert image_path.read_bytes() == image
    assert len(upgraded.group("community").characters) == 14
    # 删除新传奇、替换另一位肖像后，重启不复活、不覆盖。
    presets.delete_character("legendary-volo")
    presets.set_portrait("legendary-durnan", base64.b64encode(image).decode(), "image/png")
    restarted = presets.load_library()
    assert restarted.find_character("legendary-volo") is None
    assert presets.read_portrait("legendary-durnan") == (image, "image/png")


def test_upgrade_keeps_modified_card_and_existing_legendary_id(data_dir):
    library = legacy_library()
    library.find_character("community-1").card["personality"] = "用户修改"
    existing = presets.PresetCharacter(id="legendary-volo", name="我的瓦罗", group="custom", source="import", card={"name": "我的瓦罗"})
    library.group("custom").characters.append(existing)
    presets._write_library(library)
    updated = presets.load_library()
    assert updated.find_character("community-1").card["personality"] == "用户修改"
    assert updated.find_character("legendary-volo") == existing
    assert len([row for group in updated.groups for row in group.characters if row.id == existing.id]) == 1


@pytest.mark.parametrize("first_install", [False, True])
def test_missing_portrait_never_commits_partial_install(data_dir, monkeypatch, first_install):
    if not first_install:
        presets._write_library(legacy_library())
    path = presets.get_library_path()
    before = path.read_bytes() if path.exists() else None
    real_read = Path.read_bytes

    def fail_image(file):
        if file.name == "legendary-tasha.webp" and file.parent.parent == presets.get_seed_path().parent:
            raise FileNotFoundError("missing bundled portrait")
        return real_read(file)

    with monkeypatch.context() as scoped:
        scoped.setattr(Path, "read_bytes", fail_image)
        with pytest.raises(presets.PresetLibraryCorruptError, match="随包预置立绘缺失"):
            presets.load_library()
    assert (path.read_bytes() if path.exists() else None) == before
    assert len(presets.load_library().group("community").characters) == 13


def test_seed_assets_survive_relocated_bundle(data_dir, tmp_path, monkeypatch):
    """模拟 onedir 的资源目录；运行时无需访问原始卡包或开发机绝对路径。"""
    import shutil

    destination = tmp_path / "bundle/app/core/presets/seed"
    shutil.copytree(presets.get_seed_path().parent, destination)
    monkeypatch.setattr(presets, "get_seed_path", lambda: destination / "library.json")
    library = presets.load_library()
    assert len(library.group("community").characters) == 13
    assert presets.read_portrait("legendary-elminster")[1] == "image/webp"
    official_path, mime_type = presets.get_official_portrait_path(library.find_character("legendary-elminster"))
    assert official_path == destination / "official-portraits" / "legendary-elminster.webp"
    assert official_path.is_file() and mime_type == "image/webp"


def test_upgrade_index_commit_failure_can_retry(data_dir, monkeypatch):
    presets._write_library(legacy_library())
    path = presets.get_library_path()
    before = path.read_bytes()

    def fail_write(_library):
        raise OSError("index commit failed")

    with monkeypatch.context() as scoped:
        scoped.setattr(presets, "_write_library", fail_write)
        with pytest.raises(OSError, match="index commit failed"):
            presets.load_library()
    assert path.read_bytes() == before
    retried = presets.load_library()
    assert len(retried.group("community").characters) == 13
    assert retried.find_character("community-1") is None
