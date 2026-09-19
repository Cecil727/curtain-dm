"""R1 后端测试基座：独立数据目录 + 进程内 TestClient。

- 每个测试用 ``tmp_path`` 经 ``CURTAIN_DATA_DIR`` 注入数据目录，
  ⛔ 绝不落到 ``backend/.userdata/``（既不污染仓库，也不碰真实用户数据）。
- ``TestClient`` 进程内直调 ASGI（⛔ 不绑端口、不起常驻进程）。
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator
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
