"""合成 xlsx 的构建期契约测试；真实 237 卡由 audio_check 验收。"""

import hashlib
import importlib.util
import json
import os
from pathlib import Path

from openpyxl import Workbook
import pytest

from app.core.rag import store

SPEC = importlib.util.spec_from_file_location(
    "build_audio_library", Path(__file__).resolve().parents[2] / "scripts/build_audio_library.py"
)
audio = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audio)
SMALL_COUNTS = dict.fromkeys(audio.SOURCE_FILES.values(), 1)


@pytest.fixture
def source(tmp_path, monkeypatch):
    # 只替换模型推理；真实公共入库/SQLite vec/FTS/切块/checkpoint 均执行。
    monkeypatch.setattr(store, "embed_documents", lambda texts: [[1.0] + [0.0] * 511 for _ in texts])
    directory = tmp_path / "source"
    directory.mkdir()
    for index, filename in enumerate(audio.SOURCE_FILES):
        write_book(directory / filename, [[f"S{index}", "Boss战", "副标签 原样", "曲目 | 名",
                    " https://example.org/play?a=1&b=2 ", "作者", "123", None, "01h00min", "地牢、克苏鲁", None]])
    return directory


def write_book(path, rows, columns=11):
    workbook = Workbook()
    workbook.active.append([f"异形表头{i}" for i in range(columns)])
    for row in rows:
        workbook.active.append(row)
    workbook.save(path)
    workbook.close()


def build(source, out, **kwargs):
    return audio.build_library(source, out, expected_counts=SMALL_COUNTS, **kwargs)


def test_position_mapping_meta_text_and_ids(source):
    documents, sources = audio.read_cards(source)
    doc = documents[0]
    assert doc.meta == {
        "seq": "S0", "category": "战斗", "tag_l2": "Boss战", "tag_sub": "副标签 原样",
        "title": "曲目 | 名", "url": " https://example.org/play?a=1&b=2 ", "author": "作者",
        "plays": 123, "likes": None, "duration": "01h00min", "features": "地牢、克苏鲁", "query_scene": "",
    }
    assert len(doc.meta) == 12
    assert doc.text == "类别：战斗｜二级标签：Boss战｜副标签：副标签 原样｜曲目特点：地牢、克苏鲁｜提问场景：｜曲目名：曲目 | 名"
    assert doc.title_path == "曲库>战斗>Boss战"
    assert doc.doc_id == hashlib.sha1(b"audio-v1\nS0").hexdigest()
    assert len(documents) == 4
    assert [s["cards"] for s in sources] == [1] * 4
    assert all(s["sha256"] == hashlib.sha256((source / s["file"]).read_bytes()).hexdigest() for s in sources)


@pytest.mark.parametrize("value,expected", [(None, None), ("", None), ("乱码", None),
    ("123", 123), (123, 123), (123.0, 123), (1.5, None), ("1.5", None), (" 42 ", 42), (0, 0)])
def test_plays_likes_integer_conversion(value, expected):
    assert audio.as_int(value) == expected


def test_empty_fields_keep_positions():
    assert audio.card_text(dict.fromkeys(("category", "tag_l2", "tag_sub", "features", "query_scene", "title"), "")) == (
        "类别：｜二级标签：｜副标签：｜曲目特点：｜提问场景：｜曲目名：")


def test_version_stability_and_change(source):
    first, _ = audio.read_cards(source, "audio-v1")
    same, _ = audio.read_cards(source, "audio-v1")
    changed, _ = audio.read_cards(source, "audio-v2")
    assert [d.doc_id for d in first] == [d.doc_id for d in same]
    assert all(a.doc_id != b.doc_id and a.text == b.text for a, b in zip(first, changed, strict=True))


@pytest.mark.parametrize("case", ["duplicate", "empty", "missing_seq", "columns", "multiline", "too_long"])
def test_invalid_source_fails_before_ingest(source, tmp_path, monkeypatch, case):
    names = list(audio.SOURCE_FILES)
    row = ["S0", "标签", "", "曲目", "url", "作者", 1, 2, "1min", "", ""]
    if case == "duplicate":
        write_book(source / names[1], [row])
    elif case == "empty":
        write_book(source / names[0], [])
    elif case == "missing_seq":
        row[0] = None
        write_book(source / names[0], [row])
    elif case == "columns":
        write_book(source / names[0], [row + ["多余列"]], columns=12)
    else:
        row[9] = "原文\n换行" if case == "multiline" else "长" * 500
        write_book(source / names[0], [row])
    def forbidden(*args, **kwargs):
        pytest.fail("无效源不应调用 register_documents")
    monkeypatch.setattr(audio, "register_documents", forbidden)
    out = tmp_path / "product"
    with pytest.raises(audio.DataError) as error:
        build(source, out)
    if case == "duplicate":
        assert "S0" in str(error.value) and all(name in str(error.value) for name in names[:2])
    assert not out.exists()
    assert not list(tmp_path.glob(".audio-stage-*"))


def test_production_count_gate(source, tmp_path, monkeypatch):
    monkeypatch.setattr(audio, "register_documents", lambda *a, **k: pytest.fail("计数门先于入库"))
    with pytest.raises(audio.DataError, match="卡数不符"):
        audio.build_library(source, tmp_path / "out")


def test_all_empty_rows_skipped_and_old_sources_ignored(source):
    filename = next(iter(audio.SOURCE_FILES))
    row = ["S0", "标签", None, "曲目", None, None, None, None, None, None, None]
    write_book(source / filename, [row, [None] * 11, [None] * 11])
    (source / "DM助手预设音乐库实例.xlsx").write_text("不合法的旧版文件，不得消费", encoding="utf-8")
    documents, _ = audio.read_cards(source)
    assert len(documents) == 4
    assert documents[0].meta["url"] == "" and documents[0].meta["plays"] is None


def test_build_manifest_db_sources_sidecars_and_rebuild(source, tmp_path):
    out = tmp_path / "out"
    before_source = {p.name: p.read_bytes() for p in source.iterdir()}
    first = build(source, out, version="test-audio")
    assert first["version"] == "test-audio"
    assert first["cardTotal"] == 4 and first["byCategory"] == SMALL_COUNTS
    assert first["embeddingModel"] == "BAAI/bge-small-zh-v1.5" and first["embeddingDim"] == 512
    assert first["dbBytes"] == (out / "db/audio.db").stat().st_size
    assert first == json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    audio.datetime.fromisoformat(first["builtAt"])
    assert audio.sidecars(out / "db/audio.db") == []
    assert not list(tmp_path.glob(".audio-stage-*"))
    with audio.staging_data_dir(out), audio.db_connect("audio") as conn:
        docs = conn.execute("SELECT doc_id, content, meta FROM documents").fetchall()
        assert len(docs) == conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 4
        assert conn.execute("SELECT COUNT(*) FROM vec_index").fetchone()[0] == 4
        assert conn.execute("SELECT COUNT(*) FROM fts_index").fetchone()[0] == 4
        for doc in docs:
            assert conn.execute("SELECT content FROM chunks WHERE doc_id=?", (doc[0],)).fetchone()[0] == doc[1]
            assert json.loads(doc[2])["url"] == " https://example.org/play?a=1&b=2 "
    sources = (out / "SOURCES.md").read_text(encoding="utf-8")
    assert len([line for line in sources.splitlines() if line.startswith("| S")]) == 4
    assert "曲目 &#124; 名" in sources and "不分发音频文件" in sources
    second = build(source, out, version="test-audio")
    assert second["cardTotal"] == first["cardTotal"] and second["byCategory"] == first["byCategory"]
    assert audio.sidecars(out / "db/audio.db") == []
    assert before_source == {p.name: p.read_bytes() for p in source.iterdir()}


@pytest.mark.parametrize("previous", [None, "previous-data-dir"])
@pytest.mark.parametrize("fail", [False, True])
def test_environment_restoration(source, tmp_path, monkeypatch, previous, fail):
    key = audio.config_core.DATA_DIR_ENV_VAR
    if previous is None:
        monkeypatch.delenv(key, raising=False)
    else:
        monkeypatch.setenv(key, previous)
    if fail:
        def broken(*args, **kwargs):
            assert os.environ[key] != previous
            raise RuntimeError("模拟嵌入失败")
        monkeypatch.setattr(audio, "register_documents", broken)
        with pytest.raises(RuntimeError, match="模拟嵌入失败"):
            build(source, tmp_path / "out")
        assert not (tmp_path / "out").exists()
    else:
        build(source, tmp_path / "out")
    assert os.environ.get(key) == previous
    assert not list(tmp_path.glob(".audio-stage-*"))


def test_failed_rebuild_preserves_existing_product(source, tmp_path, monkeypatch):
    out = tmp_path / "out"
    build(source, out)
    before = {p.relative_to(out): p.read_bytes() for p in out.rglob("*") if p.is_file()}
    def broken(*args, **kwargs):
        raise RuntimeError("模型失败")
    monkeypatch.setattr(audio, "register_documents", broken)
    with pytest.raises(RuntimeError):
        build(source, out)
    assert before == {p.relative_to(out): p.read_bytes() for p in out.rglob("*") if p.is_file()}


def test_stats_readonly_and_cli_exit_codes(source, tmp_path, monkeypatch, capsys):
    out = tmp_path / "out"
    build(source, out)
    before = {p.relative_to(out): p.read_bytes() for p in out.rglob("*") if p.is_file()}
    assert audio.main(["--out", str(out), "--stats"]) == 0
    assert '"cardTotal": 4' in capsys.readouterr().out
    assert before == {p.relative_to(out): p.read_bytes() for p in out.rglob("*") if p.is_file()}
    assert audio.main(["--source", str(source), "--out", str(out)]) == 1
    assert audio.main(["--source", str(tmp_path / "missing"), "--out", str(out)]) == 2
    monkeypatch.setattr(audio, "build_library", lambda *a: None)
    assert audio.main(["--source", str(source), "--out", str(out)]) == 0


def test_source_output_overlap_rejected(source):
    for out in (source, source / "out", source.parent):
        with pytest.raises(audio.DataError, match="互不包含"):
            build(source, out)
