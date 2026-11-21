"""F-03-6 麦克风单开规则唯一入口；仅进程内存，不关联在飞 ASR 请求。"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Literal

from app.core.npc_scope import DEFAULT_NPC_SCOPE, NPC_SESSION_SCOPES, NpcSessionScope


@dataclass(frozen=True, slots=True)
class MicTarget:
    kind: Literal["console", "npc"]
    npc_id: str | None = None
    scope: NpcSessionScope = DEFAULT_NPC_SCOPE

    def __post_init__(self) -> None:
        if self.kind == "console" and self.npc_id is None and self.scope == DEFAULT_NPC_SCOPE:
            return
        if (self.kind == "npc" and isinstance(self.npc_id, str) and self.npc_id.strip()
                and self.scope in NPC_SESSION_SCOPES):
            return
        raise ValueError("麦克风目标须为 console（无 npcId）或 npc（非空 npcId）")


@dataclass(frozen=True, slots=True)
class MicStatus:
    holder: MicTarget | None
    revision: int


@dataclass(frozen=True, slots=True)
class MicAcquired(MicStatus):
    evicted: MicTarget | None


class MicLock:
    """单事件循环内共享；锁覆盖读写及响应快照，revision 只计身份变化。"""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._holder: MicTarget | None = None
        self._revision = 0

    async def status(self) -> MicStatus:
        async with self._lock:
            return MicStatus(self._holder, self._revision)

    async def acquire(self, target: MicTarget) -> MicAcquired:
        async with self._lock:
            evicted = None
            if self._holder != target:
                evicted = self._holder
                self._holder = target
                self._revision += 1
            return MicAcquired(self._holder, self._revision, evicted)

    async def release(self, target: MicTarget) -> MicStatus:
        async with self._lock:
            if self._holder == target:
                self._holder = None
                self._revision += 1
            return MicStatus(self._holder, self._revision)


# 每个后端进程一份；重启自然归零，无配置/档案/数据库依赖。
mic_lock = MicLock()
