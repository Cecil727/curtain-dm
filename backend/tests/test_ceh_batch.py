"""幕间收尾轮 包 C+E+H：S2 文档级提交边界 / S6 chunking clamp / S3 sidecar attempt 复位 /
PROFILE_REQUIRED 一等码 / session 条数上限 500 + truncatedBefore。

全部用例 hermetic：``tmp_path`` / 合成文档 / 源码静态断言 / monkeypatch；
⛔ 不读真实资源库、⛔ 不调 LLM、⛔ 不起 server。前端侧（包 E）由
``frontend/scripts/smoke-vault.mjs`` / ``smoke-console-ui.mjs`` 锁死。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core import config as config_core
from app.core.console import session_store
from app.core.console.session_store import SESSION_MAX_MESSAGES
from app.core.rag.chunking import _hard_cut, chunk_text
from app.core.rag.store import (
    CHUNKS_TABLE,
    DOCS_TABLE,
    FTS_TABLE,
    VEC_TABLE,
    DocumentInput,
    register_documents,
)
from app.db import DB_KIND_GLOBAL_CORPUS, db_connect

# ---------------------------------------------------------------------------
# 包 C · S2：commit 点只落在文档边界
# ---------------------------------------------------------------------------


def _three_chunk_document(doc_id: str, char: str) -> DocumentInput:
    """造一篇恰好 3 块的文档（``chunk_size=40`` 下三段各自成块，段间必超上限）。"""
    return DocumentInput(doc_id=doc_id, text="\n\n".join(char * 30 for _ in range(3)))


@pytest.mark.usefixtures("embedding_model")
def test_commit_boundary_is_document_level(
    data_dir: Path,  # noqa: ARG001
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """S2：多文档批次中途注入失败 → 已 commit 文档完整、失败文档零残留、重投幂等。"""
    import app.core.rag.store as store_mod

    docs = [
        _three_chunk_document("s2-doc-a", "甲"),
        _three_chunk_document("s2-doc-b", "乙"),
        _three_chunk_document("s2-doc-c", "丙"),
    ]

    original_insert_vectors = store_mod.insert_vectors
    calls = {"count": 0}

    def _failing_insert_vectors(conn, table_name, vectors):  # noqa: ANN001, ANN201
        calls["count"] += 1
        if calls["count"] == 5:  # 第 2 篇文档的第 2 块 → 文档中途崩溃
            raise RuntimeError("注入失败：文档中途崩溃")
        return original_insert_vectors(conn, table_name, vectors)

    monkeypatch.setattr(store_mod, "insert_vectors", _failing_insert_vectors)
    with pytest.raises(RuntimeError, match="注入失败"):
        register_documents(
            docs, db_kind=DB_KIND_GLOBAL_CORPUS, chunk_size=40, overlap=0, commit_every=2
        )

    # 显式单项还原（⛔ 不用 monkeypatch.undo()：会把 data_dir fixture 的 setenv 一并撤销）
    monkeypatch.setattr(store_mod, "insert_vectors", original_insert_vectors)

    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        assert [
            row["doc_id"] for row in conn.execute(f"SELECT doc_id FROM {DOCS_TABLE}").fetchall()
        ] == ["s2-doc-a"]
        for table in (CHUNKS_TABLE, VEC_TABLE, FTS_TABLE):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 3
        # 三表一致：chunks 里也只应有已提交那一篇文档
        assert (
            conn.execute(f"SELECT COUNT(DISTINCT doc_id) FROM {CHUNKS_TABLE}").fetchone()[0] == 1
        )

    # 重投：失败文档整篇重新入库（幂等判重兜住「从未提交」），成功文档仍跳过
    results = register_documents(
        docs, db_kind=DB_KIND_GLOBAL_CORPUS, chunk_size=40, overlap=0, commit_every=2
    )
    assert [(r.doc_id, r.skipped, r.chunk_count) for r in results] == [
        ("s2-doc-a", True, 3),
        ("s2-doc-b", False, 3),
        ("s2-doc-c", False, 3),
    ]


# ---------------------------------------------------------------------------
# 包 C · S6：chunking 装载宽度 clamp
# ---------------------------------------------------------------------------


def test_hard_cut_clamps_pack_room_at_pathological_overlap() -> None:
    """S6：overlap ≥ chunk_size 的病态参数不得产生 ≤0 装载宽度（0 崩 / 负数丢字）。"""
    text = "".join(f"第{i}句。" for i in range(12))

    # ① overlap == chunk_size：旧实现 pack_room=0 → range(step=0) 直接抛错
    equal_blocks = _hard_cut(text, chunk_size=20, overlap=20, prefix="")
    assert equal_blocks
    assert all(block for block in equal_blocks)
    assert all(f"第{i}句。" in "".join(equal_blocks) for i in range(12))

    # ② overlap > chunk_size：旧实现 pack_room<0 → 按逗号切片静默丢字（整段凭空消失）
    over_blocks = _hard_cut(text, chunk_size=20, overlap=60, prefix="")
    assert over_blocks
    assert all(f"第{i}句。" in "".join(over_blocks) for i in range(12))


def test_chunk_text_tolerates_overlap_close_to_size_with_long_heading() -> None:
    """S6：公开入口下长标题挤掉 room（overlap ≥ room）也不挂死、不丢字。"""
    heading = "# " + "标" * 8  # 标题行 9 字 → room = chunk_size - 10 < overlap
    paragraph = "".join(f"第{i}小句。" for i in range(60))
    chunks = chunk_text(f"{heading}\n{paragraph}", chunk_size=50, overlap=45)

    assert chunks
    joined = "".join(chunk.content for chunk in chunks)
    assert all(f"第{i}小句。" in joined for i in range(60))


# ---------------------------------------------------------------------------
# 包 C · S3：sidecar 健康拉起后 attempt 复位
# ---------------------------------------------------------------------------


def test_sidecar_attempt_reset_follows_healthy_check() -> None:
    """S3：健康检查通过后 attempt 归零（重启预算重置），复位点紧跟该检查。"""
    source = (
        Path(__file__).resolve().parents[2] / "src-tauri" / "src" / "sidecar.rs"
    ).read_text(encoding="utf-8")

    healthy_at = source.index("if self.wait_until_healthy() {")
    reset_at = source.index("attempt = 0;")
    assert healthy_at < reset_at < healthy_at + 400
    assert "fn wait_until_healthy(&self) -> bool" in source
    assert "attempt += 1" in source  # 拉起失败 / 意外退出两条计数路径仍在


# ---------------------------------------------------------------------------
# 包 H：session 条数上限 500 + truncatedBefore
# ---------------------------------------------------------------------------


def _valid_session_message() -> dict[str, object]:
    return {
        "role": "user",
        "content": "问题",
        "thinking": None,
        "references": [],
        "intent": None,
        "placeholder": False,
        "message": None,
        "finishReason": None,
        "aborted": False,
        "timestamp": "2026-09-30T00:00:00+00:00",
    }


def _write_session_document(profile: str, document: dict[str, object]) -> Path:
    path = session_store.session_path(profile)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    return path


def _read_session_document(profile: str) -> dict[str, object]:
    path = session_store.session_path(profile)
    return json.loads(path.read_text(encoding="utf-8"))


def test_append_messages_truncates_oldest_and_accumulates(data_dir: Path) -> None:  # noqa: ARG001
    """按最近 100 个完整问答轮裁剪，被截消息条数累计而非覆盖。"""
    config_core.create_profile("容量档案")
    turns = session_store.SESSION_MAX_TURNS
    messages = [message for i in range(turns + 1)
                for message in session_store.build_turn(f"问题{i}", content=f"回答{i}")]
    session_store.append_messages("容量档案", messages)

    document = _read_session_document("容量档案")
    assert document["version"] == 1
    assert document["truncatedBefore"] == 2
    assert len(document["messages"]) == SESSION_MAX_MESSAGES  # type: ignore[arg-type]
    loaded = session_store.load_messages("容量档案")
    assert len(loaded) == SESSION_MAX_MESSAGES
    assert loaded[0]["content"] == "问题1"  # 最老一条被截掉
    assert loaded[-1]["content"] == f"回答{turns}"

    session_store.append_messages("容量档案", session_store.build_turn("下一问", content="下一答"))
    document = _read_session_document("容量档案")
    assert document["truncatedBefore"] == 4  # 累计而非覆盖
    assert len(document["messages"]) == SESSION_MAX_MESSAGES  # type: ignore[arg-type]
    loaded = session_store.load_messages("容量档案")
    assert loaded[0]["content"] == "问题2"
    assert loaded[-1]["content"] == "下一答"


@pytest.mark.parametrize(
    "bad_value",
    [
        pytest.param(-1, id="negative"),
        pytest.param("3", id="string"),
        pytest.param(True, id="bool"),
        pytest.param(1.5, id="float"),
    ],
)
def test_load_document_rejects_invalid_truncated_before(
    data_dir: Path,  # noqa: ARG001
    bad_value: object,
) -> None:
    """H：truncatedBefore 非「非负 int」→ SessionCorruptError（⛔ 不静默归零）。"""
    config_core.create_profile("非法截断档案")
    _write_session_document(
        "非法截断档案",
        {
            "version": 1,
            "messages": [_valid_session_message()],
            "truncatedBefore": bad_value,
        },
    )

    with pytest.raises(session_store.SessionCorruptError):
        session_store.load_messages("非法截断档案")


def test_load_document_accepts_absent_and_valid_truncated_before(data_dir: Path) -> None:  # noqa: ARG001
    """H：缺省 0 / 合法计数照常通过（包 A 的半合法判定不被新顶层键破坏）。"""
    config_core.create_profile("合法截断档案")
    _write_session_document(
        "合法截断档案",
        {"version": 1, "messages": [_valid_session_message()], "truncatedBefore": 7},
    )
    assert [item["content"] for item in session_store.load_messages("合法截断档案")] == ["问题"]

    session_store.append_messages("合法截断档案", [session_store.user_message("新问题")])
    assert [item["content"] for item in session_store.load_messages("合法截断档案")] == [
        "问题",
        "新问题",
    ]
    assert _read_session_document("合法截断档案")["truncatedBefore"] == 7  # 未超限不改计数
