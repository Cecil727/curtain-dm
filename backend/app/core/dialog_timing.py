"""服务端对话耗时与输入构成，只记录计时、事件名和长度。"""
from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from time import perf_counter

_LOGGER = logging.getLogger(f"uvicorn.error.{__name__}")


class DialogTiming:
    def __init__(self, kind: str, task_id: str) -> None:
        self.kind = kind
        self.task_id = task_id
        self.started = perf_counter()
        self.stages: dict[str, float] = {}
        self.input_chars: dict[str, int] = {}
        self.route: str | None = None
        self.first_thinking_ms: float | None = None
        self.first_text_ms: float | None = None
        self.terminal: str | None = None

    def elapsed_ms(self) -> float:
        return round((perf_counter() - self.started) * 1000, 1)

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        started = perf_counter()
        try:
            yield
        finally:
            self.stages[name] = round((perf_counter() - started) * 1000, 1)

    def observe(self, event: str, data: Mapping[str, object]) -> None:
        if event in ("done", "error"):
            self.terminal = event
        delta = data.get("delta")
        if isinstance(delta, str) and delta.strip():
            if event == "thinking" and self.first_thinking_ms is None:
                self.first_thinking_ms = self.elapsed_ms()
            elif event == "token" and self.first_text_ms is None:
                self.first_text_ms = self.elapsed_ms()

    def log(self) -> None:
        _LOGGER.info(
            "dialog_timing kind=%s task=%s route=%s stages_ms=%s first_thinking_ms=%s first_text_ms=%s "
            "total_ms=%s terminal=%s input_chars=%s",
            self.kind, self.task_id, self.route, self.stages, self.first_thinking_ms, self.first_text_ms,
            self.elapsed_ms(), self.terminal, self.input_chars,
        )
