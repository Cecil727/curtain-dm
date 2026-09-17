"""FastAPI 生命周期使用的数据库启动接线（排期 D2-R4）。

本文件只依赖标准库，⛔ 不 import fastapi；``app.main`` 把 :func:`business_lifespan`
交给 ``FastAPI(lifespan=...)``。业务库迁移失败会记录明确日志并原样上抛，令应用 fail
fast，不带病提供服务。
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from app.db.migrations import initialize_business_db

_LOGGER = logging.getLogger(__name__)


@asynccontextmanager
async def business_lifespan(_app: object) -> AsyncIterator[None]:
    """启动时幂等迁移业务库；失败则记录日志并阻止应用启动。"""
    try:
        initialize_business_db()
    except Exception:
        _LOGGER.exception("业务库迁移失败，应用拒绝启动")
        raise
    yield


__all__ = ["business_lifespan"]
