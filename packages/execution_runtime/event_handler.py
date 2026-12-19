"""Nexus OS — Unified Execution Event Handler (Improvement 1)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class RuntimeEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(default_factory=lambda: f"revt_{uuid4().hex[:12]}")
    event_type: str
    request_id: str
    target: str
    operation: str
    agent_id: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    payload: dict[str, Any] = Field(default_factory=dict)


EventSubscriber = Callable[[RuntimeEvent], Awaitable[None]]


class RuntimeEventHandler:
    """Pub/sub event dispatcher with ring-buffer history for unified runtime observability."""

    def __init__(self, *, max_history: int = 200) -> None:
        self._subscribers: list[EventSubscriber] = []
        self._history: list[RuntimeEvent] = []
        self._max_history = max_history

    def subscribe(self, fn: EventSubscriber) -> None:
        self._subscribers.append(fn)

    async def emit(self, event: RuntimeEvent) -> None:
        self._history.append(event)
        if len(self._history) > self._max_history:
            self._history = self._history[-self._max_history :]
        for sub in self._subscribers:
            await sub(event)

    def history(self, *, request_id: str | None = None) -> list[RuntimeEvent]:
        if request_id is None:
            return list(self._history)
        return [e for e in self._history if e.request_id == request_id]
