"""R1 后端测试基座：独立数据目录 + 进程内 TestClient。

- 每个测试用 ``tmp_path`` 经 ``CURTAIN_DATA_DIR`` 注入数据目录，
  ⛔ 绝不落到 ``backend/.userdata/``（既不污染仓库，也不碰真实用户数据）。
- ``TestClient`` 进程内直调 ASGI（⛔ 不绑端口、不起常驻进程）。
"""

from __future__ import annotations

import contextlib
import json
import shutil
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core import config as config_core
from app.main import app


@pytest.fixture()
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把用户数据目录指向本次测试的临时目录。"""
    monkeypatch.setenv(config_core.DATA_DIR_ENV_VAR, str(tmp_path))
    return tmp_path


@pytest.fixture()
def make_client(data_dir: Path) -> Iterator[Callable[[], TestClient]]:
    """TestClient 工厂：可创建多个实例以模拟「重启应用」（同一 data_dir）。"""
    with contextlib.ExitStack() as stack:

        def _factory() -> TestClient:
            return stack.enter_context(TestClient(app))

        yield _factory


@pytest.fixture()
def client(make_client: Callable[[], TestClient]) -> TestClient:
    """默认客户端（进程内 ASGI，不监听任何端口）。"""
    return make_client()


@pytest.fixture(scope="session")
def embedding_model() -> None:
    """预热 fastembed 模型单例（session 级复用；模型缓存已在 .cache/fastembed）。

    首次使用才加载（~秒级），避免不涉 RAG 的测试白付加载成本。
    """
    from app.core.rag.embedding import get_embedding_model

    get_embedding_model()

# ---------------------------------------------------------------------------
# D4R1：合成随包语料库（immutable 只读读侧夹具）
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SynthCorpus:
    """合成语料资产信息（路径 + 计数，供三方对账断言使用）。"""

    resources_root: Path
    db_path: Path
    manifest_path: Path
    doc_count: int
    chunk_count: int
    manifest: dict[str, object]


def _synth_documents() -> list[object]:
    """三段最小 DND 中文文本（自编，⛔ 不搬语料）。"""
    from app.core.rag.store import DocumentInput

    return [
        DocumentInput(
            doc_id="synth-fireball",
            text="火球术：三环塑能系法术，射程 150 尺，"
            "20 尺半径球状区域爆炸，敏捷豁免失败受 8d6 火焰伤害。",
            title_path="玩家手册 > 法术详述 > 火球术",
        ),
        DocumentInput(
            doc_id="synth-opportunity-attack",
            text="借机攻击：当敌人离开你的触及范围时，"
            "你可以用反应发动一次近战攻击。",
            title_path="玩家手册 > 战斗 > 借机攻击",
        ),
        DocumentInput(
            doc_id="synth-goblin",
            text="地精：小型类人生物，AC 15，HP 7，速度 30 尺。",
            title_path="怪物图鉴 > 地精",
        ),
    ]


@pytest.fixture()
def synth_corpus_resources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, embedding_model: None
) -> SynthCorpus:
    """构造「随包只读资产」布局：``<resources>/corpus-gpl/{db/corpus-global.db,manifest.json}``。

    构建期写通道用可写 staging（``CURTAIN_DATA_DIR``）——与 ``corpus.cli --out`` 同口径；
    建库后 **checkpoint 干净关闭**再复制到 resources 布局，随后只经 ``CURTAIN_RESOURCES_DIR``
    注入（只读 immutable 读侧）。⛔ 不写仓库 ``resources/``。
    """
    from app.core import config as config_core
    from app.core.rag.store import register_documents
    from app.db import DB_KIND_GLOBAL_CORPUS

    staging = tmp_path / "corpus-staging"
    monkeypatch.setenv(config_core.DATA_DIR_ENV_VAR, str(staging))
    monkeypatch.delenv(config_core.RESOURCES_DIR_ENV_VAR, raising=False)
    results = register_documents(_synth_documents(), db_kind=DB_KIND_GLOBAL_CORPUS)
    chunk_count = sum(result.chunk_count for result in results)

    built = staging / "db" / "corpus-global.db"
    assert built.is_file(), "构建期 staging 未产出语料库"
    connection = sqlite3.connect(built)
    try:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        connection.commit()
    finally:
        connection.close()
    assert not built.with_name(built.name + "-wal").exists()

    resources_root = tmp_path / "resources"
    db_dir = resources_root / "corpus-gpl" / "db"
    db_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(built, db_dir / "corpus-global.db")

    manifest: dict[str, object] = {
        "corpus_version": "synth-test-v1",
        "built_at": "2026-09-27T00:00:00+00:00",
        "source_statement": "合成语料（测试用，非真实不全书）",
        "doc_count": len(results),
        "chunk_count": chunk_count,
        "nav_page_count": 0,
        "alias_count": 0,
        "spell_meta_count": 0,
        "nav_edges_count": 0,
    }
    manifest_path = resources_root / "corpus-gpl" / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    monkeypatch.setenv(config_core.RESOURCES_DIR_ENV_VAR, str(resources_root))
    return SynthCorpus(
        resources_root=resources_root,
        db_path=db_dir / "corpus-global.db",
        manifest_path=manifest_path,
        doc_count=len(results),
        chunk_count=chunk_count,
        manifest=manifest,
    )
