"""档案内的短期任务检查点，只供备团恢复使用。"""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from app.core.config import resolve_profile_path
from app.core.fsatomic import atomic_write_text, utc_now_iso
from app.core.ingest import FileOutcome, IngestPlan

TRACKED_KINDS = ("module_ingest", "npc_candidates", "npc_memory_points", "npc_assembly")
_LOGGER = logging.getLogger(__name__)
_TASK_ID = re.compile(r"[0-9a-f]{32}")
# Windows 的常规读取句柄在关闭前会阻止 os.replace 和 unlink。
_IO_LOCK = threading.Lock()


class TaskCheckpoint(BaseModel):
    version: Literal[1] = 1
    id: str
    task_id: str
    kind: Literal["module_ingest", "npc_candidates", "npc_memory_points", "npc_assembly"]
    created_at: str = Field(default_factory=utc_now_iso)
    label: str | None = None
    file_paths: list[str] = Field(default_factory=list)
    module_name: str | None = None
    plan: IngestPlan | None = None
    outcomes: dict[str, FileOutcome] = Field(default_factory=dict)


def _directory(profile: str) -> Path:
    return resolve_profile_path(profile, ".task-recovery")


def save(profile: str, checkpoint: TaskCheckpoint) -> None:
    path = _directory(profile) / f"{checkpoint.id}.json"
    payload = checkpoint.model_dump_json()
    with _IO_LOCK:
        atomic_write_text(path, payload)


def read(profile: str, checkpoint_id: str) -> TaskCheckpoint | None:
    if not _TASK_ID.fullmatch(checkpoint_id):
        return None
    try:
        path = _directory(profile) / f"{checkpoint_id}.json"
        with _IO_LOCK:
            payload = path.read_text(encoding="utf-8")
        checkpoint = TaskCheckpoint.model_validate_json(payload)
    except FileNotFoundError:
        return None
    except (ValidationError, ValueError):
        _LOGGER.warning("无法读取任务检查点：%s", checkpoint_id)
        return None
    if checkpoint.id != checkpoint_id or (
        checkpoint.plan is not None and checkpoint.plan.profile != profile
    ):
        return None
    return checkpoint


def list_for_profile(profile: str) -> list[TaskCheckpoint]:
    checkpoints = [checkpoint for path in _directory(profile).glob("*.json")
                   if (checkpoint := read(profile, path.stem)) is not None]
    return sorted(checkpoints, key=lambda checkpoint: checkpoint.created_at, reverse=True)


def remove(profile: str, checkpoint: TaskCheckpoint) -> None:
    path = _directory(profile) / f"{checkpoint.id}.json"
    with _IO_LOCK:
        path.unlink(missing_ok=True)
