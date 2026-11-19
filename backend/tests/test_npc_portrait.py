
"""D6R3 内容式立绘上传、文件头双检、档案路径与失败原子性，全离线。"""
import base64
import copy
import struct
import zlib
from uuid import uuid4

import pytest

from app.core import config as config_core, npc_roster
from app.core.presets import library as preset_library
from test_npc_roster import seed_id, setup_roster


def png_bytes():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (bytes.fromhex("89504e470d0a1a0a")
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes([0, 255, 0, 0, 255])))
            + chunk(b"IEND", b""))


def body(data=None, mime="image/png"):
    return {"imageBase64": base64.b64encode(png_bytes() if data is None else data).decode(), "mimeType": mime}


@pytest.fixture()
def npc(setup_roster):
    profile, state = setup_roster
    item = npc_roster.assemble_preset(profile, state["selectedIds"][0], seed_id())
    return profile, item


@pytest.mark.parametrize("mime,ext,data", [
    ("image/png", "png", png_bytes()),
    ("image/jpeg", "jpg", bytes.fromhex("ffd8ffe000") + b"jpeg"),
    ("image/webp", "webp", b"RIFF" + bytes([4, 0, 0, 0]) + b"WEBP"),
])
def test_portrait_roundtrip_projection_atomic(npc, client, monkeypatch, mime, ext, data):
    profile, item = npc
    calls = []
    original = npc_roster.atomic_write_text
    def spy(path, text):
        calls.append(path)
        return original(path, text)
    monkeypatch.setattr(npc_roster, "atomic_write_text", spy)
    response = client.post(f'/api/npc/{item["npcId"]}/portrait', json=body(data, mime))
    assert response.status_code == 200
    saved = response.json()["item"]
    assert saved == {**item, "hasPortrait": True}
    assert set(response.json()) == {"item"}
    path = npc_roster.portrait_path(profile, item["npcId"], ext)
    assert path.read_bytes() == data and calls == [npc_roster.state_path(profile)]
    assert not npc_roster.state_path(profile).read_bytes().startswith(bytes.fromhex("efbbbf"))
    read = client.get(f'/api/npc/{item["npcId"]}/portrait?bust=1')
    assert read.status_code == 200 and read.content == data and read.headers["content-type"] == mime


def test_preset_portrait_inherited_for_new_and_existing_npcs(setup_roster, client):
    profile, state = setup_roster
    preset_id = seed_id()
    first, second = state["selectedIds"]
    existing = npc_roster.assemble_preset(profile, first, preset_id)
    preset_url = f"/api/presets/{preset_id}/portrait"
    preset = client.get(preset_url)
    assert preset.status_code == 200
    preset_image = preset.content
    response = client.post("/api/npc/assemble-preset", json={"characterId": second, "presetCharacterId": preset_id})
    assert response.status_code == 200
    assembled = response.json()["item"]
    assert assembled["hasPortrait"] is True
    urls = [f'/api/npc/{item["npcId"]}/portrait' for item in (existing, assembled)]
    for url in urls:
        read = client.get(url)
        assert read.status_code == 200 and read.content == preset_image
        assert read.headers["content-type"] == preset.headers["content-type"]
    projected = client.get("/api/npc/roster").json()["state"]["items"]
    assert [item["hasPortrait"] for item in projected] == [True, True]
    assert [item["hasPortrait"] for item in npc_roster.read_state(profile)["items"]] == [False, False]
    assert not config_core.resolve_profile_path(profile, "npc_portraits").exists()

    override = png_bytes()
    assert client.post(urls[0], json=body(override)).status_code == 200
    assert client.get(urls[0]).content == override
    assert client.get(preset_url).content == preset_image

    # 删除全局预设后，独立上传的立绘仍在，另一张回落到占位图。
    assert client.delete(f"/api/presets/{preset_id}").status_code == 204
    assert client.get(urls[0]).content == override
    assert client.get(urls[1]).status_code == 404
    projected = client.get("/api/npc/roster").json()["state"]["items"]
    assert [item["hasPortrait"] for item in projected] == [True, False]


def test_all_legendary_npcs_resolve_both_portrait_styles(setup_roster, client):
    profile, state = setup_roster
    characters = preset_library.load_library().group("community").characters
    seed_dir = preset_library.get_seed_path().parent
    official = {path.stem: path for path in (seed_dir / "official-portraits").iterdir()}
    assert set(official) == {character.id for character in characters}
    assert len(official) == 13
    for character in characters:
        item = npc_roster.assemble_preset(profile, state["selectedIds"][0], character.id)
        url = f'/api/npc/{item["npcId"]}/portrait'
        official_image = client.get(url, params={"style": "official"})
        oil_image = client.get(url, params={"style": "oil"})
        official_path = official[character.id]
        assert official_image.status_code == oil_image.status_code == 200
        assert official_image.content == official_path.read_bytes()
        assert official_image.headers["content-type"] == (
            "image/jpeg" if official_path.suffix == ".jpg" else "image/webp"
        )
        assert oil_image.content == (seed_dir / "portraits" / f"{character.id}.webp").read_bytes()
        assert official_image.content != oil_image.content
        assert npc_roster.read_state(profile)["items"][0]["hasPortrait"] is False
        npc_roster.delete_item(profile, item["npcId"])


def test_custom_portraits_take_priority_in_both_styles(npc, client):
    _, item = npc
    npc_url = f'/api/npc/{item["npcId"]}/portrait'
    preset_url = f'/api/presets/{item["presetCharacterId"]}/portrait'
    preset_override = png_bytes()
    assert client.post(preset_url, json=body(preset_override)).status_code == 200
    assert all(client.get(preset_url, params={"style": style}).content == preset_override
               for style in ("official", "oil"))
    assert all(client.get(npc_url, params={"style": style}).content == preset_override
               for style in ("official", "oil"))
    npc_override = png_bytes() + b"npc"
    assert client.post(npc_url, json=body(npc_override)).status_code == 200
    assert all(client.get(npc_url, params={"style": style}).content == npc_override
               for style in ("official", "oil"))


def test_replace_same_and_different_extension(npc, client):
    profile, item = npc
    url = f'/api/npc/{item["npcId"]}/portrait'
    assert client.post(url, json=body()).status_code == 200
    changed = png_bytes() + b"new"
    assert client.post(url, json=body(changed)).status_code == 200
    assert client.get(url).content == changed
    old = npc_roster.portrait_path(profile, item["npcId"], "jpeg")
    old.write_bytes(bytes.fromhex("ffd8ff"))
    jpeg = bytes.fromhex("ffd8ff") + b"replacement"
    assert client.post(url, json=body(jpeg, "image/jpeg")).status_code == 200
    files = list(config_core.resolve_profile_path(profile, "npc_portraits").iterdir())
    assert [file.name for file in files] == [item["npcId"] + ".jpg"]
    assert client.get(url).content == jpeg


@pytest.mark.parametrize("payload", [
    body(b"fake png"), body(png_bytes(), "image/jpeg"),
    body(b"RIFFxxxxNOPE", "image/webp"), body(png_bytes(), "text/plain"),
    {"imageBase64": "@@@", "mimeType": "image/png"},
    {"imageBase64": "", "mimeType": "image/png"}, {},
    {"imageBase64": body()["imageBase64"]}, {"mimeType": "image/png"},
    {"imageBase64": 1, "mimeType": "image/png"},
])
def test_invalid_portrait_no_write(npc, client, payload):
    profile, item = npc
    before = npc_roster.state_path(profile).read_bytes()
    response = client.post(f'/api/npc/{item["npcId"]}/portrait', json=payload)
    assert response.status_code == 422 and response.json()["errorCode"] == "PORTRAIT_INVALID_FORMAT"
    assert set(response.json()) == {"errorCode", "message"}
    assert npc_roster.state_path(profile).read_bytes() == before
    assert not config_core.resolve_profile_path(profile, "npc_portraits").exists()


def test_size_boundary_and_overflow(npc, client):
    _, item = npc
    url = f'/api/npc/{item["npcId"]}/portrait'
    payload = png_bytes() + b"x" * (preset_library.MAX_PORTRAIT_BYTES - len(png_bytes()))
    assert client.post(url, json=body(payload)).status_code == 200
    response = client.post(url, json=body(payload + b"x"))
    assert response.status_code == 422 and response.json()["errorCode"] == "PORTRAIT_INVALID_FORMAT"
    assert client.get(url).content == payload


@pytest.mark.parametrize("npc_id", ["missing", uuid4().hex, "a" * 32, "f" * 32, "bad..id"])
def test_unregistered_or_invalid_id(npc, client, npc_id):
    for method in ("get", "post"):
        response = getattr(client, method)(f"/api/npc/{npc_id}/portrait",
                                            **({"json": body()} if method == "post" else {}))
        assert response.status_code == 404 and response.json()["errorCode"] == "NPC_NOT_FOUND"


def test_get_missing_flag_and_file(setup_roster, client):
    profile, state = setup_roster
    library = preset_library.load_library()
    preset = next(item for group in library.groups for item in group.characters if item.portrait is None)
    item = npc_roster.assemble_preset(profile, state["selectedIds"][0], preset.id)
    url = f'/api/npc/{item["npcId"]}/portrait'
    assert client.get(url).status_code == 404
    assert client.post(url, json=body()).status_code == 200
    npc_roster.portrait_path(profile, item["npcId"], "png").unlink()
    assert client.get(url).json()["errorCode"] == "NPC_NOT_FOUND"


@pytest.mark.parametrize("method", ["get", "post"])
def test_portrait_profile_required(data_dir, client, method):
    response = getattr(client, method)(f"/api/npc/{uuid4().hex}/portrait",
                                       **({"json": body()} if method == "post" else {}))
    assert response.status_code == 409 and response.json()["errorCode"] == "PROFILE_REQUIRED"


@pytest.mark.parametrize("failure", ["image", "roster"])
def test_atomic_failure_preserves_previous(npc, monkeypatch, failure):
    profile, item = npc
    npc_roster.set_portrait(profile, item["npcId"], body()["imageBase64"], "image/png")
    before = npc_roster.state_path(profile).read_bytes()
    path = npc_roster.portrait_path(profile, item["npcId"], "png")
    def fail(*args):
        raise OSError("atomic failure")
    monkeypatch.setattr(npc_roster, "atomic_write_bytes" if failure == "image" else "atomic_write_text", fail)
    with pytest.raises(OSError):
        npc_roster.set_portrait(profile, item["npcId"], body(png_bytes() + b"new")["imageBase64"], "image/png")
    assert path.read_bytes() == png_bytes() and npc_roster.state_path(profile).read_bytes() == before


def test_profile_isolation(npc, client):
    profile, item = npc
    url = f'/api/npc/{item["npcId"]}/portrait'
    assert client.post(url, json=body()).status_code == 200
    config_core.create_profile("other")
    config_core.set_active_profile("other")
    assert client.get(url).status_code == 404
    config_core.set_active_profile(profile)
    assert client.get(url).content == png_bytes()


def test_path_traversal_not_in_roster(npc):
    profile, _ = npc
    with pytest.raises(npc_roster.NpcNotFoundError):
        npc_roster.portrait_path(profile, "../outside", "png")
