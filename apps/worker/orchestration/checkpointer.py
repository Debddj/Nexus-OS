"""Nexus OS — Persistent checkpoint store abstractions for LangGraph workflows (Step 4.7)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from apps.worker.graphs.state import NexusState


def _utc_now() -> datetime:
    return datetime.now(UTC)


class CheckpointRecord(BaseModel):
    """Persisted snapshot of a NexusState after a single graph node."""

    model_config = ConfigDict(extra="forbid")

    checkpoint_id: str = Field(default_factory=lambda: f"ckpt_{uuid4().hex[:12]}")
    thread_id: str
    parent_checkpoint_id: str | None = None
    node_name: str
    step_number: int = Field(ge=0)
    state: dict[str, Any]
    interrupt_type: str | None = None
    interrupt_payload: dict[str, Any] | None = None
    status: str = "saved"  # saved | interrupted | resumed
    created_at: datetime = Field(default_factory=_utc_now)


class CheckpointStore(Protocol):
    """Async checkpoint persistence interface (backed by PostgreSQL in production)."""

    async def save_checkpoint(
        self,
        *,
        thread_id: str,
        node_name: str,
        step_number: int,
        state: NexusState,
        parent_checkpoint_id: str | None = None,
        interrupt_type: str | None = None,
        interrupt_payload: dict[str, Any] | None = None,
        status: str = "saved",
    ) -> CheckpointRecord: ...

    async def get_latest_checkpoint(self, thread_id: str) -> CheckpointRecord | None: ...

    async def list_checkpoints(
        self,
        thread_id: str,
        *,
        limit: int = 50,
    ) -> list[CheckpointRecord]: ...

    async def upsert_run(self, state: NexusState) -> None: ...


class InMemoryCheckpointer:
    """Async in-memory CheckpointStore for unit tests and local dry runs."""

    def __init__(self) -> None:
        self._checkpoints: dict[str, list[CheckpointRecord]] = {}
        self._runs: dict[str, dict[str, Any]] = {}

    async def save_checkpoint(
        self,
        *,
        thread_id: str,
        node_name: str,
        step_number: int,
        state: NexusState,
        parent_checkpoint_id: str | None = None,
        interrupt_type: str | None = None,
        interrupt_payload: dict[str, Any] | None = None,
        status: str = "saved",
    ) -> CheckpointRecord:
        history = self._checkpoints.setdefault(thread_id, [])
        if parent_checkpoint_id is None and history:
            parent_checkpoint_id = history[-1].checkpoint_id
        record = CheckpointRecord(
            thread_id=thread_id,
            parent_checkpoint_id=parent_checkpoint_id,
            node_name=node_name,
            step_number=step_number,
            state=state.to_graph_dict(),
            interrupt_type=interrupt_type,
            interrupt_payload=interrupt_payload,
            status=status,
        )
        history.append(record)
        return record

    async def get_latest_checkpoint(self, thread_id: str) -> CheckpointRecord | None:
        history = self._checkpoints.get(thread_id)
        if not history:
            return None
        return history[-1]

    async def list_checkpoints(
        self,
        thread_id: str,
        *,
        limit: int = 50,
    ) -> list[CheckpointRecord]:
        history = self._checkpoints.get(thread_id, [])
        return list(reversed(history[-limit:]))

    async def upsert_run(self, state: NexusState) -> None:
        self._runs[state.thread_id] = state.to_graph_dict()

    def get_run(self, thread_id: str) -> dict[str, Any] | None:
        return self._runs.get(thread_id)
