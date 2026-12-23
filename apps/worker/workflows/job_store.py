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
from typing import Protocol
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
                update={"lease_expires_at": now + timedelta(seconds=lease_seconds), "updated_at": now}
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
                update={"status": "cancelled", "cancel_requested": True, "updated_at": now}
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
                            "error": "Worker lease expired; job marked failed.",
                            "updated_at": current,
                        }
                    )
                self._jobs[job_id] = updated
                recovered.append(updated)
        return recovered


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
                    lease_expires_at TEXT
                )
                """
            )
            self._conn.commit()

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
                    claimed_by, lease_expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                ),
            )
        else:
            self._conn.execute(
                """
                UPDATE background_jobs SET
                    job_type = ?, owner_id = ?, payload_json = ?, status = ?, result_json = ?,
                    error = ?, cancel_requested = ?, attempts = ?, max_retries = ?,
                    updated_at = ?, claimed_by = ?, lease_expires_at = ?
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
                SET lease_expires_at = ?, updated_at = ?
                WHERE job_id = ? AND status = 'running' AND claimed_by = ?
                """,
                (
                    _iso(now + timedelta(seconds=lease_seconds)),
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
                                "error": "Worker lease expired; job marked failed.",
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
