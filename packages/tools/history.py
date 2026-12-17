"""Nexus OS — Tool execution history models and store interfaces."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from packages.contracts import PermissionOutcome
from packages.tools.redaction import redact_secrets
from packages.tools.schemas import PermissionLevel


def _utc_now() -> datetime:
    return datetime.now(UTC)


class ToolExecutionRecord(BaseModel):
    """Auditable record for every tool invocation (allowed, denied, pending, failed, completed)."""

    model_config = ConfigDict(extra="forbid")

    invocation_id: str
    calling_agent: str
    tool_id: str
    action: str
    sanitized_input: dict[str, Any] = Field(default_factory=dict)
    started_at: datetime = Field(default_factory=_utc_now)
    ended_at: datetime | None = None
    duration_ms: int | None = None
    output_reference: str | None = None
    output_summary: dict[str, Any] | None = None
    exit_code: int | None = None
    error: str | None = None
    permission_level: PermissionLevel
    permission_decision: PermissionOutcome
    approval_id: str | None = None
    status: str = "running"
    project_id: str | None = None
    task_id: str | None = None
    execution_id: str | None = None


class ExecutionHistoryStore(Protocol):
    """Persistence interface for ToolExecutionRecord history."""

    async def record_start(self, record: ToolExecutionRecord) -> ToolExecutionRecord: ...

    async def record_completion(
        self,
        invocation_id: str,
        *,
        ended_at: datetime,
        duration_ms: int,
        exit_code: int | None,
        output_reference: str | None,
        output_summary: dict[str, Any] | None,
        error: str | None,
        status: str,
    ) -> ToolExecutionRecord | None: ...

    async def get_record(self, invocation_id: str) -> ToolExecutionRecord | None: ...

    async def list_records(
        self,
        *,
        agent_id: str | None = None,
        tool_id: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[ToolExecutionRecord]: ...


class InMemoryExecutionHistoryStore:
    """Thread-safe/async-safe in-memory ExecutionHistoryStore with automatic secret redaction."""

    def __init__(self) -> None:
        self._records: dict[str, ToolExecutionRecord] = {}
        self._order: list[str] = []

    async def record_start(self, record: ToolExecutionRecord) -> ToolExecutionRecord:
        sanitized = record.model_copy(
            update={
                "sanitized_input": redact_secrets(record.sanitized_input),
                "output_summary": (
                    redact_secrets(record.output_summary)
                    if record.output_summary is not None
                    else None
                ),
                "error": redact_secrets(record.error) if record.error is not None else None,
            }
        )
        self._records[sanitized.invocation_id] = sanitized
        if sanitized.invocation_id not in self._order:
            self._order.append(sanitized.invocation_id)
        return sanitized

    async def record_completion(
        self,
        invocation_id: str,
        *,
        ended_at: datetime,
        duration_ms: int,
        exit_code: int | None,
        output_reference: str | None,
        output_summary: dict[str, Any] | None,
        error: str | None,
        status: str,
    ) -> ToolExecutionRecord | None:
        existing = self._records.get(invocation_id)
        if existing is None:
            return None
        updated = existing.model_copy(
            update={
                "ended_at": ended_at,
                "duration_ms": duration_ms,
                "exit_code": exit_code,
                "output_reference": output_reference,
                "output_summary": (
                    redact_secrets(output_summary) if output_summary is not None else None
                ),
                "error": redact_secrets(error) if error is not None else None,
                "status": status,
            }
        )
        self._records[invocation_id] = updated
        return updated

    async def get_record(self, invocation_id: str) -> ToolExecutionRecord | None:
        return self._records.get(invocation_id)

    async def list_records(
        self,
        *,
        agent_id: str | None = None,
        tool_id: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[ToolExecutionRecord]:
        results: list[ToolExecutionRecord] = []
        for inv_id in reversed(self._order):
            record = self._records[inv_id]
            if agent_id is not None and record.calling_agent != agent_id:
                continue
            if tool_id is not None and record.tool_id != tool_id:
                continue
            if status is not None and record.status != status:
                continue
            results.append(record)
            if len(results) >= limit:
                break
        return results
