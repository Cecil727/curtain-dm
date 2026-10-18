"""音频路径与合成只读资产；构建脚本原封不动调用，零真实曲库写入。"""
import hashlib
import importlib.util
import json
from pathlib import Path

from openpyxl import Workbook
import pytest

from app.core import config
from app.core.audio import service
from app.core.rag import store
from app.db import DB_KIND_AUDIO, db_connect
from app.db.paths import resolve_db_target

SPEC = importlib.util.spec_from_file_location(
    "d8r2_audio_builder", Path(__file__).resolve().parents[2] / "scripts/build_audio_library.py")
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)


@pytest.fixture
def audio_library(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    counts = {}
    for i, (filename, category) in enumerate(builder.SOURCE_FILES.items()):
        workbook = Workbook()
        workbook.active.append([str(n) for n in range(11)])
        tags = ["Boss战", "  原文 标签  ", "Boss战"] if i == 0 else ["标签Z", "标签A"]
        counts[category] = len(tags)
        for n, tag in enumerate(tags):
            workbook.active.append([f"{i}-{n}", tag, "副标签", f"曲目{i}-{n}",
                f"https://example.org/{i}/{n}?a=1&b=2", "作者", 1, None, "3min", "地牢女声", "场景"])
        workbook.save(source / filename)
        workbook.close()
    monkeypatch.delenv(config.RESOURCES_DIR_ENV_VAR, raising=False)
    monkeypatch.setenv(config.DATA_DIR_ENV_VAR, str(tmp_path / "userdata"))
    monkeypatch.setattr(store, "embed_documents", lambda texts: [[1.0] + [0.0] * 511 for _ in texts])
    resources = tmp_path / "resources"
    manifest = builder.build_library(source, resources / "audio-library", expected_counts=counts)
    monkeypatch.setenv(config.RESOURCES_DIR_ENV_VAR, str(resources))
    return resources, manifest


def test_paths_three_branches(tmp_path, monkeypatch):
    monkeypatch.setenv(config.DATA_DIR_ENV_VAR, str(tmp_path / "staging"))
    monkeypatch.setenv(config.RESOURCES_DIR_ENV_VAR, str(tmp_path / "assets"))
    target = resolve_db_target(DB_KIND_AUDIO)
    assert target.readonly and target.path == tmp_path / "assets/audio-library/db/audio.db"
    assert not target.path.parent.exists()
    monkeypatch.delenv(config.RESOURCES_DIR_ENV_VAR)
    target = resolve_db_target(DB_KIND_AUDIO)
    assert not target.readonly and target.path == tmp_path / "staging/db/audio.db"
    assert target.path.parent.is_dir()
    monkeypatch.delenv(config.DATA_DIR_ENV_VAR)
    target = resolve_db_target(DB_KIND_AUDIO)
    assert target.readonly
    assert target.path == config.resolve_resources_root() / "audio-library/db/audio.db"
    with pytest.raises(ValueError):
        resolve_db_target(DB_KIND_AUDIO, profile="unexpected")


def test_presets_order_and_manifest(audio_library):
    resources, manifest = audio_library
    actual = service.presets()
    assert actual["library"] == {key: manifest[key] for key in ("version", "cardTotal", "byCategory", "builtAt")}
    assert [p["category"] for p in actual["presets"]] == list(builder.SOURCE_FILES.values())
    assert actual["presets"][0]["tags"] == ["Boss战", "  原文 标签  "]
    assert actual["presets"][1]["tags"] == ["标签Z", "标签A"]
    with db_connect(DB_KIND_AUDIO) as conn:
        rows = [json.loads(row[0]) for row in conn.execute("SELECT meta FROM documents ORDER BY rowid")]
    for group in actual["presets"]:
        expected = list(dict.fromkeys(m["tag_l2"] for m in rows if m["category"] == group["category"]))
        assert group["tags"] == expected


def test_immutable_projection_zero_sidecar(audio_library, monkeypatch):
    db = audio_library[0] / "audio-library/db/audio.db"
    before = hashlib.sha256(db.read_bytes()).hexdigest(), db.stat().st_size
    with db_connect(DB_KIND_AUDIO) as conn:
        metas = {json.loads(row[0])["seq"]: json.loads(row[0]) for row in conn.execute("SELECT meta FROM documents")}
        with pytest.raises(Exception, match="readonly|not authorized"):
            conn.execute("DELETE FROM documents")
    # 跑真实 FTS/KNN/RRF 与只读连接，仅替换模型推理，零下载。
    monkeypatch.setattr(service.retrieval, "embed_query", lambda text: [1.0] + [0.0] * 511)
    track = service.retrieve("类别：战斗｜二级标签：Boss战", 5)[0]
    assert track["url"] == metas[track["seq"]]["url"]
    assert set(track) == {"seq", "category", "tagL2", "tagSub", "title", "url", "author",
                          "plays", "likes", "duration", "features", "queryScene", "score", "channel"}
    assert track["channel"] == "hybrid"
    assert before == (hashlib.sha256(db.read_bytes()).hexdigest(), db.stat().st_size)
    assert not any(Path(str(db) + suffix).exists() for suffix in ("-wal", "-shm", "-journal"))


@pytest.mark.parametrize("damage", ["missing", "manifest", "schema"])
def test_missing_assets_explicit(tmp_path, monkeypatch, damage):
    monkeypatch.setenv(config.RESOURCES_DIR_ENV_VAR, str(tmp_path))
    if damage != "missing":
        directory = tmp_path / "audio-library/db"
        directory.mkdir(parents=True)
        (directory / "audio.db").write_bytes(b"invalid sqlite")
        (directory.parent / "manifest.json").write_text("{}", encoding="utf-8")
    with pytest.raises(service.AudioLibraryError, match="曲库未就绪"):
        service.presets()
    assert not (tmp_path / "db/audio.db").exists()
