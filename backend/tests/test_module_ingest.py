"""D3-R3 模组投喂向量化线测试（hermetic：fixture 全合成，``CURTAIN_DATA_DIR=tmp_path``）。

覆盖（任务卡拍板 #11）：

- 解码链四分支（BOM / utf-8 strict / gb18030 / 全失败 replace + failed=True）；
- 三格式解析（txt 三编码 / docx Heading→Markdown 标题行 + 表格 / pdf 文本层）+
  损坏 docx / 损坏 pdf / 乱码 txt → 显式失败类别；
- 管线：扩展名白名单拒绝计数、缺失计数、空壳计数、doc_id 幂等、meta 含 module_id；
- ``require_active_profile`` 四态：空 → 抛错且不静默建档 / 有值 → 规范名 /
  档案悬空 → 抛错 / 任务创建锁定档案（中途切换不影响写入目标）；
- 新 kind 注册防漂移 + params 校验（绝对路径 / 非空 / 白名单 / 未知字段）；
- 任务端到端：进度 percent 单调不减、失败文件显式计数不崩任务、取消生效；
- api 层：无激活档案 → 409 PROFILE_REQUIRED（且不建 save/）；有档案 → 创建成功；
- 两档案隔离：各自检索命中自己、互查 top-k 内无对方标记。

合成 fixture 生成器复用 ``backend/scripts/module_check.py``（单一出处，⛔ 真实
模组正文不进测试）。
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import shutil
import sys
import time
from pathlib import Path
from typing import get_args

import pytest

from app.core import config as config_core
from app.core import ingest as ingest_core
from app.core import tasks as tasks_core
from app.core.ingest import pipeline as ingest_pipeline
from app.core.ingest import decoding as decoding_core
from app.core.ingest import parsers as parsers_core
from app.core.rag.retrieval import search
from app.core.rag.store import DOCS_TABLE
from app.db import DB_KIND_MODULE_KB, db_connect

# 全文件共用独立数据目录（conftest 的 ``data_dir``）：⛔ 任何测试都不写 backend/.userdata/
pytestmark = pytest.mark.usefixtures("data_dir")

# 合成 fixture 生成器单一出处 = backend/scripts/module_check.py
_MODULE_CHECK_PATH = Path(__file__).resolve().parents[1] / "scripts" / "module_check.py"
_spec = importlib.util.spec_from_file_location("module_check", _MODULE_CHECK_PATH)
assert _spec is not None and _spec.loader is not None
module_check = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("module_check", module_check)
_spec.loader.exec_module(module_check)


# ---------------------------------------------------------------------------
# 测试基建
# ---------------------------------------------------------------------------


def _activate_profile(name: str) -> str:
    """建并激活档案，返回规范名。"""
    config_core.create_profile(name)
    config_core.set_active_profile(name)
    return name


def _drain_task(params: dict, manager: tasks_core.TaskManager | None = None):
    """创建 module_ingest 任务并收全事件，返回 (终态快照, 事件列表)。"""

    async def scenario():
        mgr = manager or tasks_core.TaskManager()
        snapshot = mgr.create("module_ingest", params)
        events = [event async for event in mgr.stream_events(snapshot.task_id)]
        return mgr.get(snapshot.task_id), events

    return asyncio.run(scenario())


def _done_result(events: list[tasks_core.TaskEvent]) -> dict:
    done = next(event for event in events if event.event == "done")
    result = done.data.get("result")
    assert isinstance(result, dict), "done 事件缺少 result 载荷"
    return result


def _doc_rows(profile: str) -> list[tuple[str, str]]:
    with db_connect(DB_KIND_MODULE_KB, profile=profile) as conn:
        return conn.execute(f"SELECT doc_id, meta FROM {DOCS_TABLE}").fetchall()


# ---------------------------------------------------------------------------
# 解码链四分支
# ---------------------------------------------------------------------------


def test_decode_utf8_without_bom() -> None:
    result = decoding_core.decode_bytes("你好，旅人。".encode("utf-8"))
    assert result.encoding == decoding_core.ENC_UTF8
    assert result.failed is False
    assert "旅人" in result.text


def test_decode_utf8_bom() -> None:
    result = decoding_core.decode_bytes(b"\xef\xbb\xbf" + " bom 开头".encode("utf-8"))
    assert result.encoding == decoding_core.ENC_UTF8_SIG
    assert result.failed is False
    assert not result.text.startswith("\ufeff")


def test_decode_gb18030_fallback() -> None:
    result = decoding_core.decode_bytes("龙与地下城，繁简混合測試。".encode("gb18030"))
    assert result.encoding == decoding_core.ENC_GB18030
    assert result.failed is False
    assert "龙与地下城" in result.text


def test_decode_failure_explicit() -> None:
    result = decoding_core.decode_bytes(module_check.GARBAGE_BYTES)
    assert result.failed is True
    assert result.encoding == decoding_core.ENC_GB18030_REPLACE
    assert "\ufffd" in result.text  # replace 保底只用于计数列清单，⛔ 不入库


# ---------------------------------------------------------------------------
# 三格式解析 + 失败类别
# ---------------------------------------------------------------------------


def test_parse_txt_three_encodings(tmp_path: Path) -> None:
    cases = [
        ("a.txt", "无 BOM 文本".encode("utf-8"), "utf-8"),
        ("b.txt", b"\xef\xbb\xbf" + "BOM 文本".encode("utf-8"), "utf-8-sig"),
        ("c.txt", "国标编码文本".encode("gb18030"), "gb18030"),
    ]
    for name, payload, expected_enc in cases:
        path = tmp_path / name
        path.write_bytes(payload)
        parsed = parsers_core.parse_txt(path)
        assert parsed.fmt == parsers_core.FORMAT_TXT
        assert parsed.detail["source_encoding"] == expected_enc


def test_parse_txt_decode_failed(tmp_path: Path) -> None:
    path = tmp_path / "garbage.txt"
    path.write_bytes(module_check.GARBAGE_BYTES)
    with pytest.raises(parsers_core.IngestParseError) as excinfo:
        parsers_core.parse_txt(path)
    assert excinfo.value.category == parsers_core.CATEGORY_DECODE_FAILED


def test_parse_docx_heading_and_table(tmp_path: Path) -> None:
    path = tmp_path / "chapter.docx"
    module_check.write_synthetic_docx(path, zh_marker="苍银")
    parsed = parsers_core.parse_docx(path)
    assert parsed.fmt == parsers_core.FORMAT_DOCX
    assert "# 第一章 苍银龙之影" in parsed.text  # Heading 1 → Markdown 标题行
    assert "## 苍银龙巢穴" in parsed.text  # Heading 2
    assert "苍银雏龙 | AC16 HP42" in parsed.text  # 表格行
    assert parsed.detail["heading_count"] == 2
    assert parsed.detail["table_count"] == 1


def test_parse_docx_broken(tmp_path: Path) -> None:
    path = tmp_path / "broken.docx"
    path.write_bytes("不是 zip".encode("utf-8"))
    with pytest.raises(parsers_core.IngestParseError) as excinfo:
        parsers_core.parse_docx(path)
    assert excinfo.value.category == parsers_core.CATEGORY_PARSE_FAILED


def test_parse_pdf_text_layer(tmp_path: Path) -> None:
    path = tmp_path / "handout.pdf"
    path.write_bytes(module_check.build_minimal_pdf(["HELLO STARLIGHT RITE", "second line"]))
    parsed = parsers_core.parse_pdf(path)
    assert parsed.fmt == parsers_core.FORMAT_PDF
    assert "HELLO STARLIGHT RITE" in parsed.text
    assert parsed.detail["page_count"] == 1


def test_parse_pdf_broken(tmp_path: Path) -> None:
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"%PDF-1.4 corrupted garbage without xref")
    with pytest.raises(parsers_core.IngestParseError) as excinfo:
        parsers_core.parse_pdf(path)
    assert excinfo.value.category == parsers_core.CATEGORY_PARSE_FAILED


# ---------------------------------------------------------------------------
# 管线：白名单 / 缺失 / 空壳 / 幂等 / meta
# ---------------------------------------------------------------------------


def test_build_plan_whitelist_and_default_name(tmp_path: Path) -> None:
    module = module_check.write_synthetic_module(
        tmp_path / "mod", zh_marker="苍银", ascii_marker="AZUREWING"
    )
    plan = ingest_core.build_plan([str(module)], None, "档案X")
    assert len(plan.candidates) == 7  # 8 件 - 1 png 拒绝
    unsupported = [o for o in plan.settled if o.category == ingest_core.CAT_UNSUPPORTED]
    assert [o.rel_path for o in unsupported] == ["cover.png"]
    assert plan.module_name == "boss_bom"  # 省略 moduleName = 首候选主文件名
    assert plan.module_id == ingest_core.module_id_for("档案X", "boss_bom")


def test_build_plan_missing_file_counted(tmp_path: Path) -> None:
    plan = ingest_core.build_plan([str(tmp_path / "nope.txt")], None, "档案X")
    assert not plan.candidates
    assert [o.category for o in plan.settled] == [ingest_core.CAT_MISSING]


def test_ingest_one_empty_shell(tmp_path: Path) -> None:
    blank = tmp_path / "blank.txt"
    blank.write_text("   \n\n  ", encoding="utf-8")
    plan = ingest_core.build_plan([str(blank)], None, "档案X")
    outcome = ingest_core.ingest_one(plan.candidates[0], plan)
    assert outcome.category == ingest_core.CAT_EMPTY
    assert outcome.chunk_count == 0


def test_ingest_doc_id_idempotent(tmp_path: Path, data_dir: Path) -> None:
    _activate_profile("幂等档案")
    module = module_check.write_synthetic_module(
        tmp_path / "mod", zh_marker="苍银", ascii_marker="AZUREWING"
    )
    plan = ingest_core.build_plan([str(module)], "幂等模组", "幂等档案")
    first = [ingest_core.ingest_one(item, plan) for item in plan.candidates]
    ingested = sum(1 for o in first if o.category == ingest_core.CAT_INGESTED)
    assert ingested == module_check.SYNTHETIC_INGESTED
    failed = {o.category for o in first} - {ingest_core.CAT_INGESTED}
    assert failed == {ingest_core.CAT_DECODE_FAILED, ingest_core.CAT_PARSE_FAILED}

    second = [ingest_core.ingest_one(item, plan) for item in plan.candidates]
    skipped = sum(1 for o in second if o.category == ingest_core.CAT_SKIPPED)
    assert skipped == module_check.SYNTHETIC_INGESTED

    rows = _doc_rows("幂等档案")
    assert len(rows) == module_check.SYNTHETIC_INGESTED  # chunks 不翻倍（doc 行数不变）
    expected_module_id = ingest_core.module_id_for("幂等档案", "幂等模组")
    for _doc_id, raw_meta in rows:
        meta = json.loads(raw_meta)
        assert meta["module_id"] == expected_module_id
        assert meta["source_file"].endswith((".txt", ".docx", ".pdf"))
        assert meta["format"] in {"txt", "docx", "pdf"}
        assert meta["corpus_version"] == plan.corpus_version


# ---------------------------------------------------------------------------
# D5R3-FIX：归档后清理当前档案 inbox 源副本
# ---------------------------------------------------------------------------


def test_inbox_source_removed_after_copied_and_skipped_archive(data_dir: Path) -> None:
    profile = _activate_profile("清理档案")
    inbox = config_core.resolve_profile_path(profile, "inbox")
    inbox.mkdir()
    source = inbox / "abcd1234-入口.txt"
    content = "绿龙巢穴入口位于森林深处。"
    source.write_text(content, encoding="utf-8")

    first_plan = ingest_core.build_plan([str(source)], "清理模组", profile)
    first = ingest_core.ingest_one(first_plan.candidates[0], first_plan)
    archived = config_core.resolve_profile_path(
        profile, "modules", "清理模组", source.name
    )
    assert first.category == ingest_core.CAT_INGESTED
    assert first.archive == ingest_core.ARCHIVE_COPIED
    assert archived.read_text(encoding="utf-8") == content
    assert not source.exists()

    source.write_text(content, encoding="utf-8")
    second_plan = ingest_core.build_plan([str(source)], "清理模组", profile)
    second = ingest_core.ingest_one(second_plan.candidates[0], second_plan)
    assert second.category == ingest_core.CAT_SKIPPED
    assert second.archive == ingest_core.ARCHIVE_SKIPPED
    assert archived.read_text(encoding="utf-8") == content
    assert not source.exists()


def test_inbox_failures_and_rejections_keep_source(data_dir: Path) -> None:
    profile = _activate_profile("保留档案")
    inbox = config_core.resolve_profile_path(profile, "inbox")
    inbox.mkdir()
    broken = inbox / "broken.docx"
    broken.write_bytes(b"invalid docx")
    broken_plan = ingest_core.build_plan([str(broken)], "保留模组", profile)
    outcome = ingest_core.ingest_one(broken_plan.candidates[0], broken_plan)
    assert outcome.category == ingest_core.CAT_PARSE_FAILED
    assert broken.is_file()

    rejected = inbox / "cover.png"
    rejected.write_bytes(module_check.PNG_BYTES)
    rejected_plan = ingest_core.build_plan([str(rejected)], "保留模组", profile)
    assert [item.category for item in rejected_plan.settled] == [
        ingest_core.CAT_UNSUPPORTED
    ]
    assert rejected.is_file()

    conflict = inbox / "conflict.txt"
    conflict.write_text("新版", encoding="utf-8")
    archived = config_core.resolve_profile_path(
        profile, "modules", "保留模组", conflict.name
    )
    archived.parent.mkdir(parents=True)
    archived.write_text("旧版", encoding="utf-8")
    conflict_plan = ingest_core.build_plan([str(conflict)], "保留模组", profile)
    assert [item.category for item in conflict_plan.settled] == [
        ingest_core.CAT_SOURCE_CONFLICT
    ]
    assert conflict.is_file()


def test_failed_archive_keeps_inbox_source(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = _activate_profile("归档失败档案")
    source = config_core.resolve_profile_path(profile, "inbox", "source.txt")
    source.parent.mkdir()
    source.write_text("归档失败也应保留源文件。", encoding="utf-8")
    plan = ingest_core.build_plan([str(source)], "归档失败模组", profile)
    monkeypatch.setattr(
        ingest_pipeline, "_archive_source", lambda item, plan: ingest_core.ARCHIVE_FAILED
    )
    outcome = ingest_core.ingest_one(plan.candidates[0], plan)
    assert outcome.category == ingest_core.CAT_INGESTED
    assert outcome.archive == ingest_core.ARCHIVE_FAILED
    assert source.is_file()


def test_inbox_unlink_failure_only_warns(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    profile = _activate_profile("删除告警档案")
    source = config_core.resolve_profile_path(profile, "inbox", "locked.txt")
    source.parent.mkdir()
    source.write_text("文件锁定时仍须完成投喂。", encoding="utf-8")
    plan = ingest_core.build_plan([str(source)], "删除告警模组", profile)
    original_unlink = Path.unlink

    def deny_source_unlink(path: Path, *args: object, **kwargs: object) -> None:
        if path == source:
            raise PermissionError("locked")
        original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", deny_source_unlink)
    outcome = ingest_core.ingest_one(plan.candidates[0], plan)
    report = ingest_core.finalize_report(plan, [outcome])
    assert outcome.category == ingest_core.CAT_INGESTED
    assert outcome.archive == ingest_core.ARCHIVE_COPIED
    assert source.is_file()
    assert report.to_event_payload()["failedTotal"] == 0
    assert "无法清理已归档的 inbox 副本" in caplog.text


def test_external_source_is_never_removed(tmp_path: Path, data_dir: Path) -> None:
    profile = _activate_profile("外部源档案")
    source = tmp_path / "outside.txt"
    source.write_text("脚本直喂源文件。", encoding="utf-8")
    plan = ingest_core.build_plan([str(source)], "外部源模组", profile)
    outcome = ingest_core.ingest_one(plan.candidates[0], plan)
    archived = config_core.resolve_profile_path(
        profile, "modules", "外部源模组", source.name
    )
    assert outcome.archive == ingest_core.ARCHIVE_COPIED
    assert source.is_file()
    assert archived.read_text(encoding="utf-8") == source.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# require_active_profile 四态
# ---------------------------------------------------------------------------


def test_require_active_profile_empty(data_dir: Path) -> None:
    with pytest.raises(config_core.ProfileRequiredError):
        config_core.require_active_profile()
    assert not config_core.get_save_dir().exists()  # ⛔ 不静默建默认档案


def test_require_active_profile_returns_canonical_name() -> None:
    _activate_profile("我的档案")
    assert config_core.require_active_profile() == "我的档案"


def test_require_active_profile_dangling_profile() -> None:
    _activate_profile("悬空档案")
    shutil.rmtree(config_core.resolve_profile_path("悬空档案"))
    with pytest.raises(config_core.ProfileRequiredError):
        config_core.require_active_profile()


def test_module_ingest_creation_locks_profile(tmp_path: Path, data_dir: Path) -> None:
    config_core.create_profile("锁定甲")
    config_core.create_profile("锁定乙")
    config_core.set_active_profile("锁定甲")
    module = module_check.write_synthetic_module(
        tmp_path / "mod", zh_marker="苍银", ascii_marker="AZUREWING"
    )

    async def scenario():
        manager = tasks_core.TaskManager()
        snapshot = manager.create(
            "module_ingest", {"filePaths": [str(module)], "moduleName": "锁定模组"}
        )
        # 同一同步段内切换档案（执行体尚未运行）→ 任务仍应写入创建时锁定的「锁定甲」
        config_core.set_active_profile("锁定乙")
        events = [event async for event in manager.stream_events(snapshot.task_id)]
        return events

    events = asyncio.run(scenario())
    result = _done_result(events)
    assert result["profile"] == "锁定甲"
    assert len(_doc_rows("锁定甲")) == module_check.SYNTHETIC_INGESTED
    # 档案乙的 module-kb.db 不应被本任务创建
    assert not (data_dir / "save" / "锁定乙" / "module-kb.db").exists()


def test_module_ingest_creation_requires_profile(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("内容", encoding="utf-8")

    async def scenario():
        tasks_core.TaskManager().create("module_ingest", {"filePaths": [str(target)]})

    with pytest.raises(config_core.ProfileRequiredError):
        asyncio.run(scenario())


# ---------------------------------------------------------------------------
# kind 注册防漂移 + params 校验
# ---------------------------------------------------------------------------


def test_module_ingest_kind_registered() -> None:
    assert "module_ingest" in tasks_core.TASK_KINDS
    assert "module_ingest" in get_args(tasks_core.TaskKind)
    assert tasks_core._PARAMS_MODELS["module_ingest"] is tasks_core.ModuleIngestParams  # noqa: SLF001


def test_params_relative_path_rejected() -> None:
    with pytest.raises(tasks_core.TaskInvalidError):
        tasks_core.validate_task_params("module_ingest", {"filePaths": ["relative/a.txt"]})


def test_params_empty_file_list_rejected() -> None:
    with pytest.raises(tasks_core.TaskInvalidError):
        tasks_core.validate_task_params("module_ingest", {"filePaths": []})


def test_params_explicit_unsupported_extension_rejected(tmp_path: Path) -> None:
    png = tmp_path / "cover.png"
    png.write_bytes(module_check.PNG_BYTES)
    with pytest.raises(tasks_core.TaskInvalidError):
        tasks_core.validate_task_params("module_ingest", {"filePaths": [str(png)]})


def test_params_unknown_field_rejected(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("内容", encoding="utf-8")
    with pytest.raises(tasks_core.TaskInvalidError):
        tasks_core.validate_task_params(
            "module_ingest", {"filePaths": [str(target)], "bogus": 1}
        )


def test_params_blank_module_name_rejected(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("内容", encoding="utf-8")
    with pytest.raises(tasks_core.TaskInvalidError):
        tasks_core.validate_task_params(
            "module_ingest", {"filePaths": [str(target)], "moduleName": "   "}
        )


def test_params_directory_entry_allowed(tmp_path: Path) -> None:
    params = tasks_core.validate_task_params(
        "module_ingest", {"filePaths": [str(tmp_path)], "moduleName": "有效"}
    )
    assert isinstance(params, tasks_core.ModuleIngestParams)
    assert params.module_name == "有效"


# ---------------------------------------------------------------------------
# 任务端到端：进度单调 / 失败计数不崩任务 / 取消
# ---------------------------------------------------------------------------


def test_module_ingest_task_end_to_end(tmp_path: Path, data_dir: Path) -> None:
    _activate_profile("投喂档案")
    module = module_check.write_synthetic_module(
        tmp_path / "mod", zh_marker="苍银", ascii_marker="AZUREWING"
    )
    snapshot, events = _drain_task({"filePaths": [str(module)], "moduleName": "合成模组"})
    assert snapshot.status == "completed"

    percents = [int(e.data["percent"]) for e in events if e.event == "progress"]
    assert percents and percents[0] == 0 and percents[-1] == 100
    assert all(b >= a for a, b in zip(percents, percents[1:])), percents

    result = _done_result(events)
    assert result["total"] == module_check.SYNTHETIC_TOTAL
    assert result["ingested"] == module_check.SYNTHETIC_INGESTED
    assert result["failedTotal"] == module_check.SYNTHETIC_TOTAL - module_check.SYNTHETIC_INGESTED
    assert len(result["failed"]["unsupportedExt"]) == 1
    assert len(result["failed"]["decodeFailed"]) == 1
    assert len(result["failed"]["parseFailed"]) == 1
    assert result["moduleId"] == ingest_core.module_id_for("投喂档案", "合成模组")

    assert len(_doc_rows("投喂档案")) == module_check.SYNTHETIC_INGESTED
    # 源文件归档：save/<档案>/modules/<模组名>/ 下 5 件（失败件不归档）
    archive_dir = data_dir / "save" / "投喂档案" / "modules" / "合成模组"
    archived = [p for p in archive_dir.rglob("*") if p.is_file()]
    assert len(archived) == module_check.SYNTHETIC_INGESTED


def test_module_ingest_failures_do_not_crash_task(tmp_path: Path) -> None:
    _activate_profile("失败档案")
    garbage = tmp_path / "garbage.txt"
    garbage.write_bytes(module_check.GARBAGE_BYTES)
    broken = tmp_path / "broken.docx"
    broken.write_bytes("伪 docx".encode("utf-8"))
    snapshot, events = _drain_task(
        {"filePaths": [str(garbage), str(broken)], "moduleName": "全败模组"}
    )
    assert snapshot.status == "completed"  # 失败文件显式计数，⛔ 不崩任务
    result = _done_result(events)
    assert result["ingested"] == 0
    assert result["failedTotal"] == 2

    db_path = config_core.resolve_profile_path("失败档案", "module-kb.db")
    if db_path.exists():
        rows = _doc_rows("失败档案")
        assert rows == []  # 解析失败零入库


def test_module_ingest_cancel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _activate_profile("取消档案")
    module = module_check.write_synthetic_module(
        tmp_path / "mod", zh_marker="苍银", ascii_marker="AZUREWING"
    )
    real_ingest_one = ingest_core.ingest_one

    def slow_ingest_one(item, plan):  # noqa: ANN001, ANN202 - 测试桩
        time.sleep(0.2)
        return real_ingest_one(item, plan)

    monkeypatch.setattr(ingest_core, "ingest_one", slow_ingest_one)

    async def scenario():
        manager = tasks_core.TaskManager()
        snapshot = manager.create(
            "module_ingest", {"filePaths": [str(module)], "moduleName": "取消模组"}
        )
        await asyncio.sleep(0.05)  # 让执行体进入文件循环
        cancelled = await manager.cancel(snapshot.task_id)
        events = [event async for event in manager.stream_events(snapshot.task_id)]
        return cancelled, events

    cancelled, events = asyncio.run(scenario())
    assert cancelled.status == "cancelled"
    terminal = events[-1]
    assert terminal.event == "done"
    assert terminal.data["finishReason"] == "aborted"


# ---------------------------------------------------------------------------
# api 层：409 PROFILE_REQUIRED / 创建成功
# ---------------------------------------------------------------------------


def test_api_module_ingest_requires_profile(client, tmp_path: Path, data_dir: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("合成文本", encoding="utf-8")
    response = client.post(
        "/api/tasks",
        json={"kind": "module_ingest", "params": {"filePaths": [str(target)]}},
    )
    assert response.status_code == 409
    body = response.json()
    assert body["errorCode"] == "PROFILE_REQUIRED"
    assert "message" in body
    assert not (data_dir / "save").exists()  # ⛔ 不静默建档


def test_api_module_ingest_invalid_params_422(client, tmp_path: Path) -> None:
    response = client.post(
        "/api/tasks",
        json={"kind": "module_ingest", "params": {"filePaths": ["relative/a.txt"]}},
    )
    assert response.status_code == 422
    assert response.json()["errorCode"] == "TASK_INVALID"


def test_api_module_ingest_created_with_profile(client, tmp_path: Path) -> None:
    _activate_profile("接口档案")
    target = tmp_path / "a.txt"
    target.write_text("接口投喂合成文本，苍银龙王在此沉睡。" * 3, encoding="utf-8")
    response = client.post(
        "/api/tasks",
        json={
            "kind": "module_ingest",
            "params": {"filePaths": [str(target)], "moduleName": "接口模组"},
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "module_ingest"

    task_id = body["taskId"]
    deadline = time.monotonic() + 60
    status = body["status"]
    while status not in {"completed", "cancelled", "failed"}:
        assert time.monotonic() < deadline, "任务 60s 未终局"
        time.sleep(0.2)
        status = client.get(f"/api/tasks/{task_id}").json()["status"]
    assert status == "completed"
    assert len(_doc_rows("接口档案")) == 1


# ---------------------------------------------------------------------------
# 两档案隔离
# ---------------------------------------------------------------------------


def test_two_profile_isolation(tmp_path: Path) -> None:
    module_a = module_check.write_synthetic_module(
        tmp_path / "mod-a", zh_marker="苍银", ascii_marker="AZUREWING"
    )
    module_b = module_check.write_synthetic_module(
        tmp_path / "mod-b", zh_marker="赤铜", ascii_marker="CRIMSONWING"
    )
    for profile, module_dir, module_name in (
        ("隔离甲", module_a, "模组甲"),
        ("隔离乙", module_b, "模组乙"),
    ):
        _activate_profile(profile)
        snapshot, _events = _drain_task(
            {"filePaths": [str(module_dir)], "moduleName": module_name}
        )
        assert snapshot.status == "completed"

    hits_a = search("苍银龙王", db_kind=DB_KIND_MODULE_KB, profile="隔离甲", top_k=3)
    assert any("苍银" in hit.content for hit in hits_a)
    hits_cross = search("苍银龙王", db_kind=DB_KIND_MODULE_KB, profile="隔离乙", top_k=5)
    assert all("苍银" not in hit.content for hit in hits_cross)
    hits_b = search("赤铜龙王", db_kind=DB_KIND_MODULE_KB, profile="隔离乙", top_k=3)
    assert any("赤铜" in hit.content for hit in hits_b)
    hits_cross_b = search("赤铜龙王", db_kind=DB_KIND_MODULE_KB, profile="隔离甲", top_k=5)
    assert all("赤铜" not in hit.content for hit in hits_cross_b)