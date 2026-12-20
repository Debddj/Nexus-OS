"""Nexus OS — Agent execution tracking (Phase 5.5 Stage 1).

This module is deliberately *not* the cross-system execution lifecycle owner.
It is an agent-local record tracker and cancellation registry used by
:class:`~apps.worker.runtime.agent_executor.DynamicAgentExecutor` to account for
one agent invocation (model choice, tokens, attempts, latency).

Cross-system concerns — policy, resource admission, execution identity,
correlation IDs, cancellation propagation, central events, and evaluation —
belong to :class:`packages.execution_runtime.UnifiedExecutionManager`. When an
agent runs under the unified runtime, the unified request id is passed through
as ``correlation_id`` so both records can be joined.

``ExecutionManager`` remains as a backward-compatible alias for
``AgentExecutionTracker``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


def _utc_now() -> datetime:
    return datetime.now(UTC)


class ExecutionRecord(BaseModel):
    """Tracked record of one dynamic agent invocation."""

    model_config = ConfigDict(extra="forbid")

    execution_id: str = Field(default_factory=lambda: f"aexec_{uuid4().hex[:12]}")
    correlation_id: str | None = None
    agent_id: str
    model_id: str
    run_id: str | None = None
    task_id: str | None = None
    mode: str = "llm"  # llm | fallback
    status: str = "running"  # running | completed | failed | timed_out | cancelled
    attempts: int = 1
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    error: str | None = None
    started_at: datetime = Field(default_factory=_utc_now)
    completed_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class AgentExecutionTracker:
    """In-memory tracker for agent-local execution records and cancellation flags."""

    def __init__(self) -> None:
        self._records: dict[str, ExecutionRecord] = {}
        self._cancelled_runs: set[str] = set()

    def start(
        self,
        *,
        agent_id: str,
        model_id: str,
        run_id: str | None = None,
        task_id: str | None = None,
        mode: str = "llm",
        correlation_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ExecutionRecord:
        rec = ExecutionRecord(
            agent_id=agent_id,
            model_id=model_id,
            run_id=run_id,
            task_id=task_id,
            mode=mode,
            correlation_id=correlation_id,
            metadata=dict(metadata or {}),
        )
        self._records[rec.execution_id] = rec
        return rec

    def finish(
        self,
        execution_id: str,
        *,
        status: str,
        attempts: int = 1,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        latency_ms: int = 0,
        error: str | None = None,
    ) -> ExecutionRecord:
        rec = self._records[execution_id]
        updated = rec.model_copy(
            update={
                "status": status,
                "attempts": attempts,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "latency_ms": latency_ms,
                "error": error,
                "completed_at": _utc_now(),
            }
        )
        self._records[execution_id] = updated
        return updated

    def cancel_run(self, run_id: str) -> None:
        self._cancelled_runs.add(run_id)

    def is_run_cancelled(self, run_id: str | None) -> bool:
        return bool(run_id and run_id in self._cancelled_runs)

    def get(self, execution_id: str) -> ExecutionRecord | None:
        return self._records.get(execution_id)

    def list_all(
        self,
        *,
        run_id: str | None = None,
        correlation_id: str | None = None,
    ) -> list[ExecutionRecord]:
        items = list(self._records.values())
        if run_id is not None:
            items = [r for r in items if r.run_id == run_id]
        if correlation_id is not None:
            items = [r for r in items if r.correlation_id == correlation_id]
        return items


# Backward-compatible alias. New code should use AgentExecutionTracker for
# agent-local records and UnifiedExecutionManager for cross-system lifecycle.
ExecutionManager = AgentExecutionTracker
