"""D4R1 新增错误码的**唯一出处**（红线管控：本轮恰四个）。

监督方拍板 #4（2026-09-27）：除下列四码外 ⛔ 不得新增第 5 个错误码；真需要时**停下报告**。
其余场景一律复用既有码：``TASK_INVALID`` / ``PROFILE_REQUIRED`` / ``CONFIG_INVALID`` /
``LLM_* 五码``（见 :mod:`app.core.llm.errors`）。

============= ====== ==================================================================
code          HTTP   触发
============= ====== ==================================================================
RETRIEVAL_INVALID 422 ``/api/retrieval/*`` 请求体非法（query 空/超长、topK 越界、scope 非法）
DICT_INVALID      422 ``/api/dict/rewrite`` 请求体非法（text 空/超长、hint 类型错）
NOT_IMPLEMENTED   501 ``/api/retrieval/search`` 的 ``scope=npc`` 结构化占位（NPC 记忆点库 Day 6）
CORPUS_NOT_FOUND  500 全局语料资产缺失 / 打不开 / manifest 损坏（corpus-meta 与 search 共用）
============= ====== ==================================================================

放 core 层的理由与 :mod:`app.core.llm.errors` 五码同款：进度/流内 error 事件（
``console_chat`` 任务）也必须能引用同一份码表，而 core 层 ⛔ 不 import fastapi。
HTTP 状态码映射只在 api 层（见 ``app/api/modules/retrieval.py`` / ``dict.py``）。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

#: ``/api/retrieval/*`` 请求体非法（422）
ERROR_CODE_RETRIEVAL_INVALID: Final[str] = "RETRIEVAL_INVALID"

#: ``/api/dict/rewrite`` 请求体非法（422）
ERROR_CODE_DICT_INVALID: Final[str] = "DICT_INVALID"

#: 结构化占位：``scope=npc``（501）
ERROR_CODE_NOT_IMPLEMENTED: Final[str] = "NOT_IMPLEMENTED"

#: 全局语料资产缺失 / 损坏（500；``console_chat`` 流内 error 事件复用同码）
ERROR_CODE_CORPUS_NOT_FOUND: Final[str] = "CORPUS_NOT_FOUND"

#: 本轮新增四码（防漂移测试的唯一对照表；⛔ 顺序与集合都不可增删）
D4R1_ERROR_CODES: Final[tuple[str, str, str, str]] = (
    ERROR_CODE_RETRIEVAL_INVALID,
    ERROR_CODE_DICT_INVALID,
    ERROR_CODE_NOT_IMPLEMENTED,
    ERROR_CODE_CORPUS_NOT_FOUND,
)

#: 四码 → 中文短标签（日志 / 提示文案用；⛔ 不含任何凭据）
D4R1_ERROR_CODE_LABELS: Final[Mapping[str, str]] = {
    ERROR_CODE_RETRIEVAL_INVALID: "检索请求体非法",
    ERROR_CODE_DICT_INVALID: "叙事化重写请求体非法",
    ERROR_CODE_NOT_IMPLEMENTED: "该检索范围尚未实现",
    ERROR_CODE_CORPUS_NOT_FOUND: "全局知识库资产缺失或损坏",
}

__all__ = [
    "D4R1_ERROR_CODES",
    "D4R1_ERROR_CODE_LABELS",
    "ERROR_CODE_CORPUS_NOT_FOUND",
    "ERROR_CODE_DICT_INVALID",
    "ERROR_CODE_NOT_IMPLEMENTED",
    "ERROR_CODE_RETRIEVAL_INVALID",
]