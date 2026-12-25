"""Nexus OS — Durable/distributed resource lease coordinator (Phase 6.5 Stage 2).

The in-process ``asyncio.Semaphore`` scheduler in :mod:`resource_manager`
remains the zero-configuration default. When multiple worker processes must
share capacity limits and provider rate-limit state, a
:class:`ResourceLeaseStore` coordinator backed by SQLite WAL provides atomic
cross-process admission, lease expiry recovery, and durable provider cooldown.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


def utc_now() -> datetime:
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


def default_lease_db_path() -> Path:
    env_path = os.environ.get("NEXUS_RESOURCE_LEASE_DB")
    if env_path:
        return Path(env_path)
    return Path(__file__).resolve().parents[2] / "storage" / "runtime" / "resource_leases.db"


class ResourceLeaseRecord(BaseModel):
    """Durable record of one acquired resource lease."""

    model_config = ConfigDict(extra="forbid")

    lease_id: str = Field(default_factory=lambda: f"lease_{uuid4().hex[:12]}")
    resource: str
    holder: str | None = None
    provider: str | None = None
    project_id: str | None = None
    agent_id: str | None = None
    acquired_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime
    released_at: datetime | None = None
    status: str = "active"  # active | released | expired

    def is_active(self, now: datetime | None = None) -> bool:
        if self.status != "active":
            return False
        current = now or utc_now()
        expires = self.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        return expires > current


class LeaseSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    active_model_requests: int = 0
    active_sandboxes: int = 0
    active_by_provider: dict[str, int] = Field(default_factory=dict)
    active_by_project: dict[str, int] = Field(default_factory=dict)
    active_by_agent: dict[str, int] = Field(default_factory=dict)
    rate_limited_providers: list[str] = Field(default_factory=list)


class ResourceLeaseStore(Protocol):
    def acquire(
        self,
        *,
        resource: str,
        holder: str | None = None,
        provider: str | None = None,
        project_id: str | None = None,
        agent_id: str | None = None,
        max_total: int,
        max_provider: int | None = None,
        max_project: int | None = None,
        max_agent: int | None = None,
        lease_seconds: float = 300.0,
        now: datetime | None = None,
    ) -> ResourceLeaseRecord | None: ...

    def release(self, lease_id: str) -> bool: ...

    def renew(self, lease_id: str, lease_seconds: float) -> bool: ...

    def snapshot(self, *, now: datetime | None = None) -> LeaseSnapshot: ...

    def set_rate_limit(self, provider: str, until: datetime) -> None: ...

    def get_rate_limits(self, *, now: datetime | None = None) -> dict[str, datetime]: ...

    def recover_expired(self, *, now: datetime | None = None) -> list[ResourceLeaseRecord]: ...


def _counts_active(
    records: list[ResourceLeaseRecord], now: datetime
) -> tuple[int, int, dict[str, int], dict[str, int], dict[str, int]]:
    active = [r for r in records if r.is_active(now)]
    models = sum(1 for r in active if r.resource == "model")
    sandboxes = sum(1 for r in active if r.resource == "sandbox")
    by_provider: dict[str, int] = {}
    by_project: dict[str, int] = {}
    by_agent: dict[str, int] = {}
    for r in active:
        if r.provider:
            by_provider[r.provider] = by_provider.get(r.provider, 0) + 1
        if r.project_id:
            by_project[r.project_id] = by_project.get(r.project_id, 0) + 1
        if r.agent_id:
            by_agent[r.agent_id] = by_agent.get(r.agent_id, 0) + 1
    return models, sandboxes, by_provider, by_project, by_agent


class InMemoryResourceLeaseStore:
    """Process-local coordinator useful for tests of lease semantics."""

    def __init__(self) -> None:
        self._leases: dict[str, ResourceLeaseRecord] = {}
        self._rate_limits: dict[str, datetime] = {}
        self._lock = threading.RLock()

    def acquire(
        self,
        *,
        resource: str,
        holder: str | None = None,
        provider: str | None = None,
        project_id: str | None = None,
        agent_id: str | None = None,
        max_total: int,
        max_provider: int | None = None,
        max_project: int | None = None,
        max_agent: int | None = None,
        lease_seconds: float = 300.0,
        now: datetime | None = None,
    ) -> ResourceLeaseRecord | None:
        current = now or utc_now()
        with self._lock:
            self.recover_expired(now=current)
            models, sandboxes, by_provider, by_project, by_agent = _counts_active(
                list(self._leases.values()), current
            )
            total = models if resource == "model" else sandboxes if resource == "sandbox" else 0
            if total >= max_total:
                return None
            if provider and max_provider is not None and by_provider.get(provider, 0) >= max_provider:
                return None
            if project_id and max_project is not None and by_project.get(project_id, 0) >= max_project:
                return None
            if agent_id and max_agent is not None and by_agent.get(agent_id, 0) >= max_agent:
                return None
            record = ResourceLeaseRecord(
                resource=resource,
                holder=holder,
                provider=provider,
                project_id=project_id,
                agent_id=agent_id,
                acquired_at=current,
                expires_at=current + timedelta(seconds=lease_seconds),
            )
            self._leases[record.lease_id] = record
            return record

    def release(self, lease_id: str) -> bool:
        with self._lock:
            record = self._leases.get(lease_id)
            if record is None or record.status != "active":
                return False
            self._leases[lease_id] = record.model_copy(
                update={"status": "released", "released_at": utc_now()}
            )
            return True

    def renew(self, lease_id: str, lease_seconds: float) -> bool:
        with self._lock:
            record = self._leases.get(lease_id)
            if record is None or record.status != "active":
                return False
            now = utc_now()
            self._leases[lease_id] = record.model_copy(
                update={"expires_at": now + timedelta(seconds=lease_seconds)}
            )
            return True

    def snapshot(self, *, now: datetime | None = None) -> LeaseSnapshot:
        current = now or utc_now()
        with self._lock:
            self.recover_expired(now=current)
            models, sandboxes, by_provider, by_project, by_agent = _counts_active(
                list(self._leases.values()), current
            )
            limited = sorted(
                provider
                for provider, until in self._rate_limits.items()
                if until > current
            )
            return LeaseSnapshot(
                active_model_requests=models,
                active_sandboxes=sandboxes,
                active_by_provider=by_provider,
                active_by_project=by_project,
                active_by_agent=by_agent,
                rate_limited_providers=limited,
            )

    def set_rate_limit(self, provider: str, until: datetime) -> None:
        with self._lock:
            self._rate_limits[provider] = until

    def get_rate_limits(self, *, now: datetime | None = None) -> dict[str, datetime]:
        current = now or utc_now()
        with self._lock:
            return {p: u for p, u in self._rate_limits.items() if u > current}

    def recover_expired(self, *, now: datetime | None = None) -> list[ResourceLeaseRecord]:
        current = now or utc_now()
        recovered: list[ResourceLeaseRecord] = []
        with self._lock:
            for lease_id, record in list(self._leases.items()):
                if record.status == "active" and not record.is_active(current):
                    updated = record.model_copy(
                        update={"status": "expired", "released_at": current}
                    )
                    self._leases[lease_id] = updated
                    recovered.append(updated)
        return recovered


class SQLiteResourceLeaseStore:
    """Atomic cross-process lease coordinator and durable rate-limit store."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else default_lease_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA busy_timeout=30000")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS resource_leases (
                    lease_id TEXT PRIMARY KEY,
                    resource TEXT NOT NULL,
                    holder TEXT,
                    provider TEXT,
                    project_id TEXT,
                    agent_id TEXT,
                    acquired_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    released_at TEXT,
                    status TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS provider_rate_limits (
                    provider TEXT PRIMARY KEY,
                    until TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row_to_lease(row: sqlite3.Row) -> ResourceLeaseRecord:
        return ResourceLeaseRecord(
            lease_id=row["lease_id"],
            resource=row["resource"],
            holder=row["holder"],
            provider=row["provider"],
            project_id=row["project_id"],
            agent_id=row["agent_id"],
            acquired_at=_parse_dt(row["acquired_at"]) or utc_now(),
            expires_at=_parse_dt(row["expires_at"]) or utc_now(),
            released_at=_parse_dt(row["released_at"]),
            status=row["status"],
        )

    def _active_rows(self, now: datetime) -> list[ResourceLeaseRecord]:
        rows = self._conn.execute(
            "SELECT * FROM resource_leases WHERE status = 'active'"
        ).fetchall()
        recovered: list[ResourceLeaseRecord] = []
        for row in rows:
            record = self._row_to_lease(row)
            if record.is_active(now):
                recovered.append(record)
        return recovered

    def _expire(self, now: datetime) -> list[ResourceLeaseRecord]:
        expired: list[ResourceLeaseRecord] = []
        rows = self._conn.execute(
            "SELECT * FROM resource_leases WHERE status = 'active'"
        ).fetchall()
        for row in rows:
            record = self._row_to_lease(row)
            if not record.is_active(now):
                updated = record.model_copy(
                    update={"status": "expired", "released_at": now}
                )
                self._conn.execute(
                    "UPDATE resource_leases SET status = ?, released_at = ? WHERE lease_id = ?",
                    ("expired", _iso(now), record.lease_id),
                )
                expired.append(updated)
        return expired

    def acquire(
        self,
        *,
        resource: str,
        holder: str | None = None,
        provider: str | None = None,
        project_id: str | None = None,
        agent_id: str | None = None,
        max_total: int,
        max_provider: int | None = None,
        max_project: int | None = None,
        max_agent: int | None = None,
        lease_seconds: float = 300.0,
        now: datetime | None = None,
    ) -> ResourceLeaseRecord | None:
        current = now or utc_now()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._expire(current)
                active = self._active_rows(current)
                models = sum(1 for r in active if r.resource == "model")
                sandboxes = sum(1 for r in active if r.resource == "sandbox")
                total = models if resource == "model" else sandboxes if resource == "sandbox" else 0
                if total >= max_total:
                    self._conn.commit()
                    return None
                if provider and max_provider is not None:
                    if sum(1 for r in active if r.provider == provider) >= max_provider:
                        self._conn.commit()
                        return None
                if project_id and max_project is not None:
                    if sum(1 for r in active if r.project_id == project_id) >= max_project:
                        self._conn.commit()
                        return None
                if agent_id and max_agent is not None:
                    if sum(1 for r in active if r.agent_id == agent_id) >= max_agent:
                        self._conn.commit()
                        return None
                record = ResourceLeaseRecord(
                    resource=resource,
                    holder=holder,
                    provider=provider,
                    project_id=project_id,
                    agent_id=agent_id,
                    acquired_at=current,
                    expires_at=current + timedelta(seconds=lease_seconds),
                )
                self._conn.execute(
                    """
                    INSERT INTO resource_leases (
                        lease_id, resource, holder, provider, project_id, agent_id,
                        acquired_at, expires_at, released_at, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, 'active')
                    """,
                    (
                        record.lease_id,
                        record.resource,
                        record.holder,
                        record.provider,
                        record.project_id,
                        record.agent_id,
                        _iso(record.acquired_at),
                        _iso(record.expires_at),
                    ),
                )
                self._conn.commit()
                return record
            except Exception:
                self._conn.rollback()
                raise

    def release(self, lease_id: str) -> bool:
        with self._lock:
            now = utc_now()
            cur = self._conn.execute(
                """
                UPDATE resource_leases SET status = 'released', released_at = ?
                WHERE lease_id = ? AND status = 'active'
                """,
                (_iso(now), lease_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def renew(self, lease_id: str, lease_seconds: float) -> bool:
        with self._lock:
            now = utc_now()
            cur = self._conn.execute(
                """
                UPDATE resource_leases SET expires_at = ?
                WHERE lease_id = ? AND status = 'active'
                """,
                (_iso(now + timedelta(seconds=lease_seconds)), lease_id),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def snapshot(self, *, now: datetime | None = None) -> LeaseSnapshot:
        current = now or utc_now()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._expire(current)
                active = self._active_rows(current)
                by_provider: dict[str, int] = {}
                by_project: dict[str, int] = {}
                by_agent: dict[str, int] = {}
                for r in active:
                    if r.provider:
                        by_provider[r.provider] = by_provider.get(r.provider, 0) + 1
                    if r.project_id:
                        by_project[r.project_id] = by_project.get(r.project_id, 0) + 1
                    if r.agent_id:
                        by_agent[r.agent_id] = by_agent.get(r.agent_id, 0) + 1
                rows = self._conn.execute(
                    "SELECT provider, until FROM provider_rate_limits"
                ).fetchall()
                limited: list[str] = []
                for row in rows:
                    until = _parse_dt(row["until"])
                    if until is not None and until > current:
                        limited.append(row["provider"])
                self._conn.commit()
                return LeaseSnapshot(
                    active_model_requests=sum(1 for r in active if r.resource == "model"),
                    active_sandboxes=sum(1 for r in active if r.resource == "sandbox"),
                    active_by_provider=by_provider,
                    active_by_project=by_project,
                    active_by_agent=by_agent,
                    rate_limited_providers=sorted(limited),
                )
            except Exception:
                self._conn.rollback()
                raise

    def set_rate_limit(self, provider: str, until: datetime) -> None:
        with self._lock:
            now = utc_now()
            self._conn.execute(
                """
                INSERT INTO provider_rate_limits (provider, until, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(provider) DO UPDATE SET
                    until = excluded.until,
                    updated_at = excluded.updated_at
                """,
                (provider, _iso(until), _iso(now)),
            )
            self._conn.commit()

    def get_rate_limits(self, *, now: datetime | None = None) -> dict[str, datetime]:
        current = now or utc_now()
        with self._lock:
            rows = self._conn.execute(
                "SELECT provider, until FROM provider_rate_limits"
            ).fetchall()
            result: dict[str, datetime] = {}
            for row in rows:
                until = _parse_dt(row["until"])
                if until is not None and until > current:
                    result[row["provider"]] = until
            return result

    def recover_expired(self, *, now: datetime | None = None) -> list[ResourceLeaseRecord]:
        current = now or utc_now()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                expired = self._expire(current)
                self._conn.commit()
                return expired
            except Exception:
                self._conn.rollback()
                raise
