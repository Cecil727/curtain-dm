"""NPC 窗口的会话入口；旧请求默认沿用开团记录。"""
from typing import Literal

NpcSessionScope = Literal["play", "prepare"]
DEFAULT_NPC_SCOPE: NpcSessionScope = "play"
NPC_SESSION_SCOPES: tuple[NpcSessionScope, ...] = ("play", "prepare")
