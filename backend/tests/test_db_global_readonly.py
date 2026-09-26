"""D4R1：全局语料库只读分支（拍板 #31 方案 A「就地只读」）+ 资源根解析。

覆盖：``resolve_resources_root()`` 解析链 / ``resolve_db_target`` 读写位 /
immutable URI 形态 / 只读连接写 helper 误用炸 RuntimeError / 只读查询零 sidecar 副产物 /
构建期 staging 仍可写（审计结论）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.core import config as config_core
from app.core.console.knowledge import search_scope
from app.db import DB_KIND_GLOBAL_CORPUS, DbTarget, resolve_db_target
from app.db.connection import build_readonly_uri, db_connect
from app.core.rag.store import FTS_TABLE
from app.db import insert_fts
from app.db.vectors import ensure_vector_table


# ---------------------------------------------------------------------------
# 资源根解析链
# ---------------------------------------------------------------------------


def test_resolve_resources_root_prefers_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``CURTAIN_RESOURCES_DIR`` 优先（测试注入 / 生产态钩子）。"""
    monkeypatch.setenv(config_core.RESOURCES_DIR_ENV_VAR, str(tmp_path))
    assert config_core.resolve_resources_root() == tmp_path


def test_resolve_resources_root_dev_fallback_probes_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    """dev 态回落：向上探测仓库根下的 ``resources/``（真实仓库存在该目录）。"""
    monkeypatch.delenv(config_core.RESOURCES_DIR_ENV_VAR, raising=False)
    root = config_core.resolve_resources_root()
    assert root.name == config_core.RESOURCES_DIRNAME
    assert (root / config_core.CORPUS_GPL_DIRNAME).is_dir()


# ---------------------------------------------------------------------------
# 读写位分支
# ---------------------------------------------------------------------------


def test_explicit_resources_yields_readonly_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """显式资源根 → 只读目标；⛔ 只读分支不建目录。"""
    monkeypatch.setenv(config_core.RESOURCES_DIR_ENV_VAR, str(tmp_path))
    monkeypatch.setenv(config_core.DATA_DIR_ENV_VAR, str(tmp_path / "data"))

    target = resolve_db_target(DB_KIND_GLOBAL_CORPUS)
    assert isinstance(target, DbTarget)
    assert target.readonly is True
    assert target.path == tmp_path / config_core.CORPUS_GPL_DIRNAME / "db" / "corpus-global.db"
    assert not target.path.parent.exists(), "只读分支不得创建目录"


def test_staging_branch_stays_writable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """构建期 staging（``CURTAIN_DATA_DIR`` = ``corpus.cli --out``）保持可写（审计结论）。"""
    monkeypatch.delenv(config_core.RESOURCES_DIR_ENV_VAR, raising=False)
    monkeypatch.setenv(config_core.DATA_DIR_ENV_VAR, str(tmp_path / "staging"))

    target = resolve_db_target(DB_KIND_GLOBAL_CORPUS)
    assert target.readonly is False
    assert target.path == tmp_path / "staging" / "db" / "corpus-global.db"
    assert target.path.parent.is_dir(), "staging 分支按需建目录"
    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        conn.execute("CREATE TABLE probe(x)")


def test_readonly_uri_shape() -> None:
    """immutable URI 形态定死（⛔ 不走样）。"""
    uri = build_readonly_uri(Path("D:/data/corpus-global.db"))
    assert uri == "file:D:/data/corpus-global.db?immutable=1"


# ---------------------------------------------------------------------------
# 只读连接行为（合成随包资产）
# ---------------------------------------------------------------------------


def test_readonly_connection_reads_synth_corpus(synth_corpus_resources: Any) -> None:
    """只读连接可正常读（documents 计数与构建期一致）。"""
    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == (
            synth_corpus_resources.doc_count
        )
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert journal_mode != "wal", "只读连接不得进入 WAL"


def test_readonly_write_helper_misuse_raises_runtime_error(
    synth_corpus_resources: Any,
) -> None:
    """写 helper（建表 / 插入）对只读随包资产调用 → 显式中文 RuntimeError。"""
    with pytest.raises(RuntimeError) as create_error:
        with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
            ensure_vector_table(conn, "vec_probe_table", 512)
    assert "\u53ea\u8bfb" in str(create_error.value)

    with pytest.raises(RuntimeError):
        with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
            insert_fts(conn, FTS_TABLE, [(99, "\u6d4b\u8bd5\u5199\u5165")])

    with pytest.raises(RuntimeError):
        with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
            conn.execute("INSERT INTO documents(doc_id, text_len, content, created_at) VALUES ('x',0,'y',0)")


def test_readonly_cross_database_attach_is_denied(synth_corpus_resources: Any) -> None:
    """跨库隔离红线：只读连接同样拒绝 ATTACH。"""
    other = synth_corpus_resources.resources_root / "other.db"
    with pytest.raises(RuntimeError):
        with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
            conn.execute(f"ATTACH DATABASE '{other.as_posix()}' AS other")


def test_readonly_query_leaves_no_sidecar_files(synth_corpus_resources: Any) -> None:
    """查询前后 resources 目录零新增 ``-wal`` / ``-shm`` / ``-journal`` 副产物。"""
    db_dir = synth_corpus_resources.db_path.parent
    before = sorted(path.name for path in db_dir.iterdir())

    hits = search_scope("\u706b\u7403\u672f", scope="global", top_k=3)
    assert hits, "合成语料应能检索命中"
    assert hits[0].scope == "global"
    assert "\u706b\u7403\u672f" in (hits[0].title_path or "")

    after = sorted(path.name for path in db_dir.iterdir())
    assert after == before
    assert not [name for name in after if name.endswith(("-wal", "-shm", "-journal"))]


def test_readonly_missing_corpus_raises_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """资产缺失：显式 CorpusUnavailableError（\u26d4 不静默空态）。"""
    from app.core.console.knowledge import CorpusUnavailableError

    monkeypatch.setenv(config_core.RESOURCES_DIR_ENV_VAR, str(tmp_path / "empty-resources"))
    with pytest.raises(CorpusUnavailableError):
        search_scope("\u706b\u7403\u672f", scope="global")