"""Nexus OS — Durable background job store (shared across API and worker processes).

SQLite in WAL mode is used as the zero-infrastructure default so job state is
shared between processes and survives restarts. The ``JobStore`` protocol allows
swapping in a PostgreSQL-backed implementation without changing queue logic.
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

TERMINAL_JOB_STATUSES = ("completed", "failed", "cancelled")


class BackgroundJob(BaseModel):
    """Durable record of one background job."""

    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(default_factory=lambda: f"job_{uuid4().hex[:12]}")
    job_type: str = "software_factory"
    owner_id: str | None = None
    payload: dict = Field(default_factory=dict)
    status: str = "queued"  # queued | running | completed | failed | cancelled
    result: dict | None = None
    error: str | None = None
    cancel_requested: bool = False
    attempts: int = 0
    max_retries: int = 0
    claimed_by: str | None = None
    lease_expires_at: datetime | None = None
    progress: float = 0.0
    progress_message: str | None = None
    last_heartbeat_at: datetime | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime) -> str:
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


def default_job_db_path() -> Path:
    env_path = os.environ.get("NEXUS_JOB_DB")
    if env_path:
        return Path(env_path)
    return Path(__file__).resolve().parents[3] / "storage" / "jobs" / "background_jobs.db"


class JobStore(Protocol):
    def create(self, job: BackgroundJob) -> None: ...

    def get(self, job_id: str) -> BackgroundJob | None: ...

    def update(self, job: BackgroundJob) -> None: ...

    def list_all(self, *, owner_id: str | None = None) -> list[BackgroundJob]: ...

    def claim(self, job_id: str, worker_id: str, lease_seconds: float) -> BackgroundJob | None: ...

    def claim_next(self, worker_id: str, lease_seconds: float) -> BackgroundJob | None: ...

    def renew_lease(self, job_id: str, worker_id: str, lease_seconds: float) -> bool: ...

    def request_cancel(self, job_id: str) -> tuple[BackgroundJob | None, bool]: ...

    def recover_expired_leases(self, *, now: datetime | None = None) -> list[BackgroundJob]: ...


class InMemoryJobStore:
    """Volatile store for unit tests."""

    def __init__(self) -> None:
        self._jobs: dict[str, BackgroundJob] = {}
        self._lock = threading.Lock()

    def create(self, job: BackgroundJob) -> None:
        with self._lock:
            if job.job_id in self._jobs:
                raise ValueError(f"Job already exists: {job.job_id}")
            self._jobs[job.job_id] = job

    def get(self, job_id: str) -> BackgroundJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def update(self, job: BackgroundJob) -> None:
        with self._lock:
            self._jobs[job.job_id] = job

    def list_all(self, *, owner_id: str | None = None) -> list[BackgroundJob]:
        with self._lock:
            items = list(self._jobs.values())
        if owner_id is not None:
            items = [j for j in items if j.owner_id == owner_id]
        items.sort(key=lambda j: j.created_at, reverse=True)
        return items

    def claim(self, job_id: str, worker_id: str, lease_seconds: float) -> BackgroundJob | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status != "queued" or job.cancel_requested:
                return None
            now = _utc_now()
            claimed = job.model_copy(
                update={
                    "status": "running",
                    "claimed_by": worker_id,
                    "attempts": job.attempts + 1,
                    "lease_expires_at": now + timedelta(seconds=lease_seconds),
                    "progress": 0.0,
                    "progress_message": "running",
                    "started_at": job.started_at or now,
                    "last_heartbeat_at": now,
                    "updated_at": now,
                }
            )
            self._jobs[job_id] = claimed
            return claimed

    def claim_next(self, worker_id: str, lease_seconds: float) -> BackgroundJob | None:
        with self._lock:
            queued = sorted(
                (j for j in self._jobs.values() if j.status == "queued" and not j.cancel_requested),
                key=lambda j: j.created_at,
            )
            if not queued:
                return None
            job = queued[0]
            now = _utc_now()
            claimed = job.model_copy(
                update={
                    "status": "running",
                    "claimed_by": worker_id,
                    "attempts": job.attempts + 1,
                    "lease_expires_at": now + timedelta(seconds=lease_seconds),
                    "progress": 0.0,
                    "progress_message": "running",
                    "started_at": job.started_at or now,
                    "last_heartbeat_at": now,
                    "updated_at": now,
                }
            )
            self._jobs[job.job_id] = claimed
            return claimed

    def renew_lease(self, job_id: str, worker_id: str, lease_seconds: float) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status != "running" or job.claimed_by != worker_id:
                return False
            now = _utc_now()
            self._jobs[job_id] = job.model_copy(
                update={
                    "lease_expires_at": now + timedelta(seconds=lease_seconds),
                    "last_heartbeat_at": now,
                    "updated_at": now,
                }
            )
            return True

    def request_cancel(self, job_id: str) -> tuple[BackgroundJob | None, bool]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None, False
            if job.status in TERMINAL_JOB_STATUSES:
                return job, False
            now = _utc_now()
            updated = job.model_copy(
                update={
                    "status": "cancelled",
                    "cancel_requested": True,
                    "progress_message": "cancelled",
                    "completed_at": now,
                    "lease_expires_at": None,
                    "updated_at": now,
                }
            )
            self._jobs[job_id] = updated
            return updated, True

    def recover_expired_leases(self, *, now: datetime | None = None) -> list[BackgroundJob]:
        current = now or _utc_now()
        recovered: list[BackgroundJob] = []
        with self._lock:
            for job_id, job in list(self._jobs.items()):
                if job.status != "running" or job.lease_expires_at is None:
                    continue
                if job.lease_expires_at > current:
                    continue
                if job.attempts <= job.max_retries:
                    updated = job.model_copy(
                        update={
                            "status": "queued",
                            "claimed_by": None,
                            "lease_expires_at": None,
                            "progress": 0.0,
                            "progress_message": "requeued after worker lease expiry",
                            "error": "Worker lease expired; job requeued.",
                            "updated_at": current,
                        }
                    )
                else:
                    updated = job.model_copy(
                        update={
                            "status": "failed",
                            "claimed_by": None,
                            "lease_expires_at": None,
                            "progress_message": "failed after worker lease expiry",
                            "error": "Worker lease expired; job marked failed.",
                            "completed_at": current,
                            "updated_at": current,
                        }
                    )
                self._jobs[job_id] = updated
                recovered.append(updated)
        return recovered


_UNSET: Any = object()


class WorkerRecord(BaseModel):
    """Durable registration and heartbeat state for a background worker."""

    model_config = ConfigDict(extra="forbid")

    worker_id: str
    queue: str = "default"
    current_job_id: str | None = None
    capabilities: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    registered_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    last_heartbeat_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    status: str = "online"  # online | busy | offline | stale


class WorkerRegistry(Protocol):
    def register(
        self,
        worker_id: str,
        *,
        queue: str = "default",
        capabilities: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> WorkerRecord: ...

    def heartbeat(
        self,
        worker_id: str,
        *,
        current_job_id: Any = _UNSET,
        status: str | None = None,
    ) -> WorkerRecord | None: ...

    def get(self, worker_id: str) -> WorkerRecord | None: ...

    def list_workers(self, *, status: str | None = None) -> list[WorkerRecord]: ...

    def unregister(self, worker_id: str) -> bool: ...

    def mark_stale(
        self, *, stale_after_seconds: float, now: datetime | None = None
    ) -> list[WorkerRecord]: ...


class InMemoryWorkerRegistry:
    """Volatile worker registry for unit tests and single-process usage."""

    def __init__(self) -> None:
        self._workers: dict[str, WorkerRecord] = {}
        self._lock = threading.Lock()

    def register(
        self,
        worker_id: str,
        *,
        queue: str = "default",
        capabilities: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> WorkerRecord:
        now = _utc_now()
        record = WorkerRecord(
            worker_id=worker_id,
            queue=queue,
            capabilities=list(capabilities or []),
            metadata=dict(metadata or {}),
            registered_at=now,
            last_heartbeat_at=now,
            status="online",
            current_job_id=None,
        )
        with self._lock:
            self._workers[worker_id] = record
        return record

    def heartbeat(
        self,
        worker_id: str,
        *,
        current_job_id: Any = _UNSET,
        status: str | None = None,
    ) -> WorkerRecord | None:
        with self._lock:
            record = self._workers.get(worker_id)
            if record is None:
                return None
            now = _utc_now()
            update: dict[str, Any] = {
                "last_heartbeat_at": now,
                "status": status or record.status,
            }
            if current_job_id is not _UNSET:
                update["current_job_id"] = current_job_id
            updated = record.model_copy(update=update)
            self._workers[worker_id] = updated
            return updated

    def get(self, worker_id: str) -> WorkerRecord | None:
        with self._lock:
            return self._workers.get(worker_id)

    def list_workers(self, *, status: str | None = None) -> list[WorkerRecord]:
        with self._lock:
            items = list(self._workers.values())
        if status is not None:
            items = [w for w in items if w.status == status]
        items.sort(key=lambda w: w.worker_id)
        return items

    def unregister(self, worker_id: str) -> bool:
        with self._lock:
            record = self._workers.get(worker_id)
            if record is None:
                return False
            self._workers[worker_id] = record.model_copy(
                update={
                    "status": "offline",
                    "current_job_id": None,
                    "last_heartbeat_at": _utc_now(),
                }
            )
            return True

    def mark_stale(
        self, *, stale_after_seconds: float, now: datetime | None = None
    ) -> list[WorkerRecord]:
        current = now or _utc_now()
        cutoff = current - timedelta(seconds=stale_after_seconds)
        marked: list[WorkerRecord] = []
        with self._lock:
            for worker_id, record in list(self._workers.items()):
                if record.status == "offline":
                    continue
                if record.last_heartbeat_at > cutoff:
                    continue
                updated = record.model_copy(
                    update={"status": "stale", "current_job_id": None}
                )
                self._workers[worker_id] = updated
                marked.append(updated)
        return marked


class SQLiteWorkerRegistry:
    """Cross-process durable worker registration and heartbeat registry."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.path = Path(db_path) if db_path is not None else default_job_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA busy_timeout=30000")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS background_workers (
                    worker_id TEXT PRIMARY KEY,
                    queue TEXT NOT NULL DEFAULT 'default',
                    current_job_id TEXT,
                    capabilities_json TEXT NOT NULL DEFAULT '[]',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    registered_at TEXT NOT NULL,
                    last_heartbeat_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'online'
                )
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> WorkerRecord:
        now = _utc_now()
        return WorkerRecord(
            worker_id=row["worker_id"],
            queue=row["queue"],
            current_job_id=row["current_job_id"],
            capabilities=json.loads(row["capabilities_json"] or "[]"),
            metadata=json.loads(row["metadata_json"] or "{}"),
            registered_at=_parse_dt(row["registered_at"]) or now,
            last_heartbeat_at=_parse_dt(row["last_heartbeat_at"]) or now,
            status=row["status"],
        )

    def register(
        self,
        worker_id: str,
        *,
        queue: str = "default",
        capabilities: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> WorkerRecord:
        now = _utc_now()
        record = WorkerRecord(
            worker_id=worker_id,
            queue=queue,
            capabilities=list(capabilities or []),
            metadata=dict(metadata or {}),
            registered_at=now,
            last_heartbeat_at=now,
            status="online",
            current_job_id=None,
        )
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO background_workers (
                    worker_id, queue, current_job_id, capabilities_json, metadata_json,
                    registered_at, last_heartbeat_at, status
                ) VALUES (?, ?, NULL, ?, ?, ?, ?, 'online')
                ON CONFLICT(worker_id) DO UPDATE SET
                    queue = excluded.queue,
                    current_job_id = NULL,
                    capabilities_json = excluded.capabilities_json,
                    metadata_json = excluded.metadata_json,
                    registered_at = excluded.registered_at,
                    last_heartbeat_at = excluded.last_heartbeat_at,
                    status = 'online'
                """,
                (
                    worker_id,
                    queue,
                    json.dumps(record.capabilities, ensure_ascii=False),
                    json.dumps(record.metadata, ensure_ascii=False),
                    _iso(record.registered_at),
                    _iso(record.last_heartbeat_at),
                ),
            )
        return record

    def heartbeat(
        self,
        worker_id: str,
        *,
        current_job_id: Any = _UNSET,
        status: str | None = None,
    ) -> WorkerRecord | None:
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT * FROM background_workers WHERE worker_id = ?", (worker_id,)
            ).fetchone()
            if row is None:
                return None
            record = self._row_to_record(row)
            now = _utc_now()
            update: dict[str, Any] = {
                "last_heartbeat_at": now,
                "status": status or record.status,
            }
            if current_job_id is not _UNSET:
                update["current_job_id"] = current_job_id
            updated = record.model_copy(update=update)
            self._conn.execute(
                """
                UPDATE background_workers SET
                    current_job_id = ?, last_heartbeat_at = ?, status = ?
                WHERE worker_id = ?
                """,
                (
                    updated.current_job_id,
                    _iso(updated.last_heartbeat_at),
                    updated.status,
                    worker_id,
                ),
            )
        return updated

    def get(self, worker_id: str) -> WorkerRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM background_workers WHERE worker_id = ?", (worker_id,)
            ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def list_workers(self, *, status: str | None = None) -> list[WorkerRecord]:
        with self._lock:
            if status is None:
                rows = self._conn.execute(
                    "SELECT * FROM background_workers ORDER BY worker_id"
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM background_workers WHERE status = ? ORDER BY worker_id",
                    (status,),
                ).fetchall()
        return [self._row_to_record(row) for row in rows]

    def unregister(self, worker_id: str) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                UPDATE background_workers
                SET status = 'offline', current_job_id = NULL, last_heartbeat_at = ?
                WHERE worker_id = ?
                """,
                (_iso(_utc_now()), worker_id),
            )
            return cur.rowcount > 0

    def mark_stale(
        self, *, stale_after_seconds: float, now: datetime | None = None
    ) -> list[WorkerRecord]:
        current = now or _utc_now()
        cutoff = current - timedelta(seconds=stale_after_seconds)
        marked: list[WorkerRecord] = []
        with self._lock, self._conn:
            rows = self._conn.execute(
                "SELECT * FROM background_workers WHERE status != 'offline'"
            ).fetchall()
            for row in rows:
                record = self._row_to_record(row)
                if record.last_heartbeat_at > cutoff:
                    continue
                updated = record.model_copy(
                    update={
                        "status": "stale",
                        "current_job_id": None,
                        "last_heartbeat_at": current,
                    }
                )
                self._conn.execute(
                    """
                    UPDATE background_workers
                    SET status = 'stale', current_job_id = NULL, last_heartbeat_at = ?
                    WHERE worker_id = ?
                    """,
                    (_iso(current), record.worker_id),
                )
                marked.append(updated)
        return marked


class SQLiteJobStore:
    """Durable SQLite-backed job store with atomic claiming and lease recovery."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else default_job_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA busy_timeout=30000")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS background_jobs (
                    job_id TEXT PRIMARY KEY,
                    job_type TEXT NOT NULL,
                    owner_id TEXT,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result_json TEXT,
                    error TEXT,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_retries INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    claimed_by TEXT,
                    lease_expires_at TEXT,
                    progress REAL NOT NULL DEFAULT 0,
                    progress_message TEXT,
                    last_heartbeat_at TEXT,
                    started_at TEXT,
                    completed_at TEXT
                )
                """
            )
            self._ensure_columns()
            self._conn.commit()

    def _ensure_columns(self) -> None:
        existing = {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(background_jobs)").fetchall()
        }
        migrations = {
            "progress": "REAL NOT NULL DEFAULT 0",
            "progress_message": "TEXT",
            "last_heartbeat_at": "TEXT",
            "started_at": "TEXT",
            "completed_at": "TEXT",
        }
        for column, definition in migrations.items():
            if column not in existing:
                self._conn.execute(
                    f"ALTER TABLE background_jobs ADD COLUMN {column} {definition}"
                )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row_to_job(row: sqlite3.Row) -> BackgroundJob:
        return BackgroundJob(
            job_id=row["job_id"],
            job_type=row["job_type"],
            owner_id=row["owner_id"],
            payload=json.loads(row["payload_json"] or "{}"),
            status=row["status"],
            result=json.loads(row["result_json"]) if row["result_json"] else None,
            error=row["error"],
            cancel_requested=bool(row["cancel_requested"]),
            attempts=int(row["attempts"]),
            max_retries=int(row["max_retries"]),
            created_at=_parse_dt(row["created_at"]) or _utc_now(),
            updated_at=_parse_dt(row["updated_at"]) or _utc_now(),
            claimed_by=row["claimed_by"],
            lease_expires_at=_parse_dt(row["lease_expires_at"]),
            progress=float(row["progress"] or 0.0),
            progress_message=row["progress_message"],
            last_heartbeat_at=_parse_dt(row["last_heartbeat_at"]),
            started_at=_parse_dt(row["started_at"]),
            completed_at=_parse_dt(row["completed_at"]),
        )

    def _write_job(self, job: BackgroundJob, *, insert: bool) -> None:
        payload_json = json.dumps(job.payload, ensure_ascii=False)
        result_json = json.dumps(job.result, ensure_ascii=False) if job.result is not None else None
        if insert:
            self._conn.execute(
                """
                INSERT INTO background_jobs (
                    job_id, job_type, owner_id, payload_json, status, result_json, error,
                    cancel_requested, attempts, max_retries, created_at, updated_at,
                    claimed_by, lease_expires_at, progress, progress_message,
                    last_heartbeat_at, started_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job.job_id,
                    job.job_type,
                    job.owner_id,
                    payload_json,
                    job.status,
                    result_json,
                    job.error,
                    int(job.cancel_requested),
                    job.attempts,
                    job.max_retries,
                    _iso(job.created_at),
                    _iso(job.updated_at),
                    job.claimed_by,
                    _iso(job.lease_expires_at) if job.lease_expires_at else None,
                    job.progress,
                    job.progress_message,
                    _iso(job.last_heartbeat_at) if job.last_heartbeat_at else None,
                    _iso(job.started_at) if job.started_at else None,
                    _iso(job.completed_at) if job.completed_at else None,
                ),
            )
        else:
            self._conn.execute(
                """
                UPDATE background_jobs SET
                    job_type = ?, owner_id = ?, payload_json = ?, status = ?, result_json = ?,
                    error = ?, cancel_requested = ?, attempts = ?, max_retries = ?,
                    updated_at = ?, claimed_by = ?, lease_expires_at = ?,
                    progress = ?, progress_message = ?, last_heartbeat_at = ?,
                    started_at = ?, completed_at = ?
                WHERE job_id = ?
                """,
                (
                    job.job_type,
                    job.owner_id,
                    payload_json,
                    job.status,
                    result_json,
                    job.error,
                    int(job.cancel_requested),
                    job.attempts,
                    job.max_retries,
                    _iso(job.updated_at),
                    job.claimed_by,
                    _iso(job.lease_expires_at) if job.lease_expires_at else None,
                    job.progress,
                    job.progress_message,
                    _iso(job.last_heartbeat_at) if job.last_heartbeat_at else None,
                    _iso(job.started_at) if job.started_at else None,
                    _iso(job.completed_at) if job.completed_at else None,
                    job.job_id,
                ),
            )

    def create(self, job: BackgroundJob) -> None:
        with self._lock:
            self._write_job(job, insert=True)
            self._conn.commit()

    def get(self, job_id: str) -> BackgroundJob | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM background_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
            return self._row_to_job(row) if row is not None else None

    def update(self, job: BackgroundJob) -> None:
        with self._lock:
            self._write_job(job, insert=False)
            self._conn.commit()

    def list_all(self, *, owner_id: str | None = None) -> list[BackgroundJob]:
        with self._lock:
            if owner_id is None:
                rows = self._conn.execute(
                    "SELECT * FROM background_jobs ORDER BY created_at DESC"
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM background_jobs WHERE owner_id = ? ORDER BY created_at DESC",
                    (owner_id,),
                ).fetchall()
            return [self._row_to_job(r) for r in rows]

    def _claim_row(self, row: sqlite3.Row, worker_id: str, lease_seconds: float) -> BackgroundJob:
        job = self._row_to_job(row)
        now = _utc_now()
        claimed = job.model_copy(
            update={
                "status": "running",
                "claimed_by": worker_id,
                "attempts": job.attempts + 1,
                "lease_expires_at": now + timedelta(seconds=lease_seconds),
                "progress": 0.0,
                "progress_message": "running",
                "started_at": job.started_at or now,
                "last_heartbeat_at": now,
                "updated_at": now,
            }
        )
        self._write_job(claimed, insert=False)
        return claimed

    def claim(self, job_id: str, worker_id: str, lease_seconds: float) -> BackgroundJob | None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    "SELECT * FROM background_jobs WHERE job_id = ?", (job_id,)
                ).fetchone()
                if row is None or row["status"] != "queued" or row["cancel_requested"]:
                    self._conn.commit()
                    return None
                claimed = self._claim_row(row, worker_id, lease_seconds)
                self._conn.commit()
                return claimed
            except Exception:
                self._conn.rollback()
                raise

    def claim_next(self, worker_id: str, lease_seconds: float) -> BackgroundJob | None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    """
                    SELECT * FROM background_jobs
                    WHERE status = 'queued' AND cancel_requested = 0
                    ORDER BY created_at ASC LIMIT 1
                    """
                ).fetchone()
                if row is None:
                    self._conn.commit()
                    return None
                claimed = self._claim_row(row, worker_id, lease_seconds)
                self._conn.commit()
                return claimed
            except Exception:
                self._conn.rollback()
                raise

    def renew_lease(self, job_id: str, worker_id: str, lease_seconds: float) -> bool:
        with self._lock:
            now = _utc_now()
            cur = self._conn.execute(
                """
                UPDATE background_jobs
                SET lease_expires_at = ?, last_heartbeat_at = ?, updated_at = ?
                WHERE job_id = ? AND status = 'running' AND claimed_by = ?
                """,
                (
                    _iso(now + timedelta(seconds=lease_seconds)),
                    _iso(now),
                    _iso(now),
                    job_id,
                    worker_id,
                ),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def request_cancel(self, job_id: str) -> tuple[BackgroundJob | None, bool]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    "SELECT * FROM background_jobs WHERE job_id = ?", (job_id,)
                ).fetchone()
                if row is None:
                    self._conn.commit()
                    return None, False
                job = self._row_to_job(row)
                if job.status in TERMINAL_JOB_STATUSES:
                    self._conn.commit()
                    return job, False
                now = _utc_now()
                updated = job.model_copy(
                    update={
                        "status": "cancelled",
                        "cancel_requested": True,
                        "progress_message": "cancelled",
                        "completed_at": now,
                        "lease_expires_at": None,
                        "updated_at": now,
                    }
                )
                self._write_job(updated, insert=False)
                self._conn.commit()
                return updated, True
            except Exception:
                self._conn.rollback()
                raise

    def recover_expired_leases(self, *, now: datetime | None = None) -> list[BackgroundJob]:
        current = now or _utc_now()
        recovered: list[BackgroundJob] = []
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                rows = self._conn.execute(
                    "SELECT * FROM background_jobs WHERE status = 'running'"
                ).fetchall()
                for row in rows:
                    job = self._row_to_job(row)
                    if job.lease_expires_at is None or job.lease_expires_at > current:
                        continue
                    if job.attempts <= job.max_retries:
                        updated = job.model_copy(
                            update={
                                "status": "queued",
                                "claimed_by": None,
                                "lease_expires_at": None,
                                "progress": 0.0,
                                "progress_message": "requeued after worker lease expiry",
                                "error": "Worker lease expired; job requeued.",
                                "updated_at": current,
                            }
                        )
                    else:
                        updated = job.model_copy(
                            update={
                                "status": "failed",
                                "claimed_by": None,
                                "lease_expires_at": None,
                                "progress_message": "failed after worker lease expiry",
                                "error": "Worker lease expired; job marked failed.",
                                "completed_at": current,
                                "updated_at": current,
                            }
                        )
                    self._write_job(updated, insert=False)
                    recovered.append(updated)
                self._conn.commit()
                return recovered
            except Exception:
                self._conn.rollback()
                raise
