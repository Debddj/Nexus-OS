"""Nexus OS — Durable execution records and cancellation registry (Phase 6.5 Stage 1).

Every unified execution lifecycle transition is persisted so execution state,
correlation IDs, evaluation outcomes, and cancellation requests survive worker
restarts and can be inspected across processes.

The default implementation is SQLite in WAL mode (zero-infrastructure, shared
across processes on one host). The :class:`ExecutionStore` protocol allows a
PostgreSQL/SQLAlchemy implementation to be swapped in without changing the
runtime manager.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

ACTIVE_EXECUTION_STATUSES = ("pending", "queued", "running")
TERMINAL_EXECUTION_STATUSES = (
    "completed",
    "failed",
    "timed_out",
    "cancelled",
    "denied",
    "approval_required",
    "throttled",
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


class DurableExecutionRecord(BaseModel):
    """Persistent record of one cross-system unified execution."""

    model_config = ConfigDict(extra="forbid")

    execution_id: str = Field(default_factory=lambda: f"exec_{uuid4().hex[:16]}")
    request_id: str
    correlation_id: str | None = None
    target: str
    operation: str
    agent_id: str = "system"
    project_id: str | None = None
    task_id: str | None = None
    status: str = "pending"
    evaluation_status: str = "not_evaluated"
    quality_score: float | None = None
    recovery_required: bool = False
    error: str | None = None
    cancel_requested: bool = False
    cancel_reason: str | None = None
    worker_id: str | None = None
    lease_expires_at: datetime | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ExecutionStore(Protocol):
    def save(self, record: DurableExecutionRecord) -> None: ...

    def get(self, execution_id: str) -> DurableExecutionRecord | None: ...

    def get_by_request_id(self, request_id: str) -> DurableExecutionRecord | None: ...

    def list_records(
        self,
        *,
        status: str | None = None,
        correlation_id: str | None = None,
        project_id: str | None = None,
        limit: int | None = None,
    ) -> list[DurableExecutionRecord]: ...

    def request_cancel(
        self, execution_id: str, *, reason: str | None = None
    ) -> DurableExecutionRecord | None: ...

    def recover_stale(
        self,
        *,
        stale_after_seconds: float = 0.0,
        now: datetime | None = None,
    ) -> list[DurableExecutionRecord]: ...


def default_execution_db_path() -> Path:
    env_path = os.environ.get("NEXUS_EXECUTION_DB")
    if env_path:
        return Path(env_path)
    return Path(__file__).resolve().parents[2] / "storage" / "runtime" / "executions.db"


class InMemoryExecutionStore:
    """Volatile store for single-process tests."""

    def __init__(self) -> None:
        self._records: dict[str, DurableExecutionRecord] = {}
        self._lock = threading.RLock()

    def save(self, record: DurableExecutionRecord) -> None:
        with self._lock:
            self._records[record.execution_id] = record

    def get(self, execution_id: str) -> DurableExecutionRecord | None:
        with self._lock:
            return self._records.get(execution_id)

    def get_by_request_id(self, request_id: str) -> DurableExecutionRecord | None:
        with self._lock:
            matches = [r for r in self._records.values() if r.request_id == request_id]
        if not matches:
            return None
        matches.sort(key=lambda r: r.created_at, reverse=True)
        return matches[0]

    def list_records(
        self,
        *,
        status: str | None = None,
        correlation_id: str | None = None,
        project_id: str | None = None,
        limit: int | None = None,
    ) -> list[DurableExecutionRecord]:
        with self._lock:
            items = list(self._records.values())
        if status is not None:
            items = [r for r in items if r.status == status]
        if correlation_id is not None:
            items = [r for r in items if r.correlation_id == correlation_id]
        if project_id is not None:
            items = [r for r in items if r.project_id == project_id]
        items.sort(key=lambda r: r.created_at, reverse=True)
        if limit is not None:
            items = items[:limit]
        return items

    def request_cancel(
        self, execution_id: str, *, reason: str | None = None
    ) -> DurableExecutionRecord | None:
        with self._lock:
            record = self._records.get(execution_id)
            if record is None:
                return None
            now = utc_now()
            updated = record.model_copy(
                update={
                    "cancel_requested": True,
                    "cancel_reason": reason or record.cancel_reason,
                    "updated_at": now,
                }
            )
            self._records[execution_id] = updated
            return updated

    def recover_stale(
        self,
        *,
        stale_after_seconds: float = 0.0,
        now: datetime | None = None,
    ) -> list[DurableExecutionRecord]:
        current = now or utc_now()
        cutoff = current - timedelta(seconds=stale_after_seconds)
        recovered: list[DurableExecutionRecord] = []
        with self._lock:
            for execution_id, record in list(self._records.items()):
                if record.status not in ACTIVE_EXECUTION_STATUSES:
                    continue
                if record.updated_at > cutoff:
                    continue
                updated = record.model_copy(
                    update={
                        "status": "failed",
                        "evaluation_status": (
                            record.evaluation_status
                            if record.evaluation_status != "not_evaluated"
                            else "failed"
                        ),
                        "recovery_required": True,
                        "error": "Worker restarted before execution completed.",
                        "completed_at": current,
                        "updated_at": current,
                    }
                )
                self._records[execution_id] = updated
                recovered.append(updated)
        return recovered


class SQLiteExecutionStore:
    """WAL-mode SQLite durable execution store shared across worker processes."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else default_execution_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA busy_timeout=30000")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS runtime_execution_records (
                    execution_id TEXT PRIMARY KEY,
                    request_id TEXT NOT NULL,
                    correlation_id TEXT,
                    target TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    project_id TEXT,
                    task_id TEXT,
                    status TEXT NOT NULL,
                    evaluation_status TEXT NOT NULL,
                    quality_score REAL,
                    recovery_required INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    cancel_reason TEXT,
                    worker_id TEXT,
                    lease_expires_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    started_at TEXT,
                    completed_at TEXT,
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                )
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> DurableExecutionRecord:
        return DurableExecutionRecord(
            execution_id=row["execution_id"],
            request_id=row["request_id"],
            correlation_id=row["correlation_id"],
            target=row["target"],
            operation=row["operation"],
            agent_id=row["agent_id"],
            project_id=row["project_id"],
            task_id=row["task_id"],
            status=row["status"],
            evaluation_status=row["evaluation_status"],
            quality_score=row["quality_score"],
            recovery_required=bool(row["recovery_required"]),
            error=row["error"],
            cancel_requested=bool(row["cancel_requested"]),
            cancel_reason=row["cancel_reason"],
            worker_id=row["worker_id"],
            lease_expires_at=_parse_dt(row["lease_expires_at"]),
            created_at=_parse_dt(row["created_at"]) or utc_now(),
            updated_at=_parse_dt(row["updated_at"]) or utc_now(),
            started_at=_parse_dt(row["started_at"]),
            completed_at=_parse_dt(row["completed_at"]),
            metadata=json.loads(row["metadata_json"] or "{}"),
        )

    def save(self, record: DurableExecutionRecord) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO runtime_execution_records (
                    execution_id, request_id, correlation_id, target, operation,
                    agent_id, project_id, task_id, status, evaluation_status,
                    quality_score, recovery_required, error, cancel_requested,
                    cancel_reason, worker_id, lease_expires_at, created_at,
                    updated_at, started_at, completed_at, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(execution_id) DO UPDATE SET
                    correlation_id = excluded.correlation_id,
                    status = excluded.status,
                    evaluation_status = excluded.evaluation_status,
                    quality_score = excluded.quality_score,
                    recovery_required = excluded.recovery_required,
                    error = excluded.error,
                    cancel_requested = excluded.cancel_requested,
                    cancel_reason = excluded.cancel_reason,
                    worker_id = excluded.worker_id,
                    lease_expires_at = excluded.lease_expires_at,
                    updated_at = excluded.updated_at,
                    started_at = excluded.started_at,
                    completed_at = excluded.completed_at,
                    metadata_json = excluded.metadata_json
                """,
                (
                    record.execution_id,
                    record.request_id,
                    record.correlation_id,
                    record.target,
                    record.operation,
                    record.agent_id,
                    record.project_id,
                    record.task_id,
                    record.status,
                    record.evaluation_status,
                    record.quality_score,
                    int(record.recovery_required),
                    record.error,
                    int(record.cancel_requested),
                    record.cancel_reason,
                    record.worker_id,
                    _iso(record.lease_expires_at),
                    _iso(record.created_at),
                    _iso(record.updated_at),
                    _iso(record.started_at),
                    _iso(record.completed_at),
                    json.dumps(record.metadata, ensure_ascii=False, default=str),
                ),
            )
            self._conn.commit()

    def get(self, execution_id: str) -> DurableExecutionRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM runtime_execution_records WHERE execution_id = ?",
                (execution_id,),
            ).fetchone()
            return self._row_to_record(row) if row is not None else None

    def get_by_request_id(self, request_id: str) -> DurableExecutionRecord | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM runtime_execution_records
                WHERE request_id = ? ORDER BY created_at DESC LIMIT 1
                """,
                (request_id,),
            ).fetchone()
            return self._row_to_record(row) if row is not None else None

    def list_records(
        self,
        *,
        status: str | None = None,
        correlation_id: str | None = None,
        project_id: str | None = None,
        limit: int | None = None,
    ) -> list[DurableExecutionRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if correlation_id is not None:
            clauses.append("correlation_id = ?")
            params.append(correlation_id)
        if project_id is not None:
            clauses.append("project_id = ?")
            params.append(project_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM runtime_execution_records {where} ORDER BY created_at DESC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
            return [self._row_to_record(row) for row in rows]

    def request_cancel(
        self, execution_id: str, *, reason: str | None = None
    ) -> DurableExecutionRecord | None:
        with self._lock:
            record = self.get(execution_id)
            if record is None:
                return None
            updated = record.model_copy(
                update={
                    "cancel_requested": True,
                    "cancel_reason": reason or record.cancel_reason,
                    "updated_at": utc_now(),
                }
            )
            self.save(updated)
            return updated

    def recover_stale(
        self,
        *,
        stale_after_seconds: float = 0.0,
        now: datetime | None = None,
    ) -> list[DurableExecutionRecord]:
        current = now or utc_now()
        cutoff = current - timedelta(seconds=stale_after_seconds)
        recovered: list[DurableExecutionRecord] = []
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                placeholder = ",".join("?" for _ in ACTIVE_EXECUTION_STATUSES)
                rows = self._conn.execute(
                    f"SELECT * FROM runtime_execution_records WHERE status IN ({placeholder})",
                    ACTIVE_EXECUTION_STATUSES,
                ).fetchall()
                for row in rows:
                    record = self._row_to_record(row)
                    if record.updated_at > cutoff:
                        continue
                    updated = record.model_copy(
                        update={
                            "status": "failed",
                            "evaluation_status": (
                                record.evaluation_status
                                if record.evaluation_status != "not_evaluated"
                                else "failed"
                            ),
                            "recovery_required": True,
                            "error": "Worker restarted before execution completed.",
                            "completed_at": current,
                            "updated_at": current,
                        }
                    )
                    self.save(updated)
                    recovered.append(updated)
                self._conn.commit()
                return recovered
            except Exception:
                self._conn.rollback()
                raise
