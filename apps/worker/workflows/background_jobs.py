"""Nexus OS — Durable Background Job Queue & Worker (Phase 5.5 Stage 9).

Job state is persisted in a cross-process store (SQLite WAL by default) so the
API and worker processes observe the same jobs and restarts do not lose work.
Jobs can be dispatched locally (same process), to an external queue worker, or
to Celery when configured.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from apps.worker.workflows.job_store import (
    TERMINAL_JOB_STATUSES,
    BackgroundJob,
    InMemoryJobStore,
    JobStore,
    SQLiteJobStore,
)

JobHandlerFn = Callable[[BackgroundJob], Awaitable[dict[str, Any]]]
JobEventFn = Callable[[str, BackgroundJob], Awaitable[None]]

__all__ = [
    "BackgroundJob",
    "BackgroundJobQueue",
    "InMemoryJobStore",
    "JobEventFn",
    "JobHandlerFn",
    "JobStore",
    "SQLiteJobStore",
]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _default_dispatcher() -> str:
    return os.environ.get("NEXUS_JOB_DISPATCH", "local").strip().lower() or "local"


class BackgroundJobQueue:
    """Durable async job queue with shared state, live events, leases, and cancellation."""

    def __init__(
        self,
        *,
        store: JobStore | None = None,
        event_callback: JobEventFn | None = None,
        worker_id: str | None = None,
        lease_seconds: float = 60.0,
        default_dispatcher: str | None = None,
        max_retries: int = 1,
    ) -> None:
        self.store: JobStore = store if store is not None else SQLiteJobStore()
        self.event_callback = event_callback
        self.worker_id = worker_id or f"worker_{uuid4().hex[:8]}"
        self.lease_seconds = lease_seconds
        self.default_dispatcher = default_dispatcher or _default_dispatcher()
        self.max_retries = max_retries
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._handlers: dict[str, JobHandlerFn] = {}

    def register_handler(self, job_type: str, handler: JobHandlerFn) -> None:
        self._handlers[job_type] = handler

    async def _emit(self, event_type: str, job: BackgroundJob) -> None:
        if self.event_callback is not None:
            await self.event_callback(event_type, job)

    async def enqueue(
        self,
        *,
        job_type: str,
        payload: dict[str, Any],
        handler: JobHandlerFn | None = None,
        owner_id: str | None = None,
        dispatcher: str | None = None,
        max_retries: int | None = None,
    ) -> BackgroundJob:
        mode = (dispatcher or self.default_dispatcher).lower()
        resolved_handler = handler or self._handlers.get(job_type)
        if mode == "local" and resolved_handler is None:
            raise ValueError(f"No handler provided or registered for job_type '{job_type}'.")
        job = BackgroundJob(
            job_type=job_type,
            owner_id=owner_id,
            payload=dict(payload),
            max_retries=self.max_retries if max_retries is None else max_retries,
        )
        self.store.create(job)
        await self._emit("job.queued", job)

        if mode == "local":
            assert resolved_handler is not None
            self._schedule_local(job.job_id, resolved_handler)
        elif mode == "celery":
            try:
                from apps.worker.workflows.celery_app import dispatch_job
            except ImportError as exc:  # pragma: no cover - optional dependency
                raise RuntimeError(
                    "Celery dispatch requested but celery is not installed."
                ) from exc
            dispatch_job(job.job_id)
        elif mode in ("worker", "queue"):
            # Persisted as queued; an external worker process claims it.
            pass
        else:
            raise ValueError(f"Unknown job dispatcher '{mode}'.")
        return job

    def _schedule_local(self, job_id: str, handler: JobHandlerFn) -> None:
        self._tasks[job_id] = asyncio.create_task(
            self._run_job(job_id, handler), name=f"nexus-{job_id}"
        )

    async def _run_job(self, job_id: str, handler: JobHandlerFn) -> None:
        claimed = self.store.claim(job_id, self.worker_id, self.lease_seconds)
        if claimed is None:
            self._tasks.pop(job_id, None)
            return
        await self._execute_claimed(claimed, handler)

    async def _heartbeat(self, job_id: str) -> None:
        interval = max(0.5, self.lease_seconds / 3.0)
        while True:
            await asyncio.sleep(interval)
            if not self.store.renew_lease(job_id, self.worker_id, self.lease_seconds):
                return

    async def _execute_claimed(self, claimed: BackgroundJob, handler: JobHandlerFn) -> BackgroundJob:
        job_id = claimed.job_id
        await self._emit("job.started", claimed)
        lease_task = asyncio.create_task(self._heartbeat(job_id))
        try:
            result = await handler(claimed)
            latest = self.store.get(job_id) or claimed
            if latest.status == "cancelled" or latest.cancel_requested:
                return latest
            done = latest.model_copy(
                update={
                    "status": "completed",
                    "result": result,
                    "error": None,
                    "updated_at": _utc_now(),
                    "lease_expires_at": None,
                }
            )
            self.store.update(done)
            await self._emit("job.completed", done)
            return done
        except asyncio.CancelledError:
            latest = self.store.get(job_id) or claimed
            if latest.status not in TERMINAL_JOB_STATUSES:
                cancelled = latest.model_copy(
                    update={
                        "status": "cancelled",
                        "error": "Job cancelled.",
                        "cancel_requested": True,
                        "updated_at": _utc_now(),
                        "lease_expires_at": None,
                    }
                )
                self.store.update(cancelled)
                await self._emit("job.cancelled", cancelled)
            raise
        except Exception as exc:
            latest = self.store.get(job_id) or claimed
            if latest.status == "cancelled" or latest.cancel_requested:
                return latest
            failed = latest.model_copy(
                update={
                    "status": "failed",
                    "error": str(exc),
                    "updated_at": _utc_now(),
                    "lease_expires_at": None,
                }
            )
            self.store.update(failed)
            await self._emit("job.failed", failed)
            return failed
        finally:
            lease_task.cancel()
            self._tasks.pop(job_id, None)

    async def _fail_missing_handler(self, claimed: BackgroundJob) -> BackgroundJob:
        failed = claimed.model_copy(
            update={
                "status": "failed",
                "error": f"No handler registered for job_type '{claimed.job_type}'.",
                "updated_at": _utc_now(),
                "lease_expires_at": None,
            }
        )
        self.store.update(failed)
        await self._emit("job.failed", failed)
        return failed

    async def run_next(self) -> BackgroundJob | None:
        """Claim and execute the oldest queued job using a registered handler."""
        claimed = self.store.claim_next(self.worker_id, self.lease_seconds)
        if claimed is None:
            return None
        handler = self._handlers.get(claimed.job_type)
        if handler is None:
            return await self._fail_missing_handler(claimed)
        return await self._execute_claimed(claimed, handler)

    async def run_job(
        self,
        job_id: str,
        handler: JobHandlerFn | None = None,
    ) -> BackgroundJob | None:
        """Claim and execute a specific queued job (used by external/Celery workers)."""
        claimed = self.store.claim(job_id, self.worker_id, self.lease_seconds)
        if claimed is None:
            return self.store.get(job_id)
        resolved = handler or self._handlers.get(claimed.job_type)
        if resolved is None:
            return await self._fail_missing_handler(claimed)
        return await self._execute_claimed(claimed, resolved)

    def recover_stale_jobs(self) -> list[BackgroundJob]:
        """Recover jobs whose worker lease expired (crash recovery)."""
        return self.store.recover_expired_leases()

    async def wait_for(self, job_id: str, *, timeout: float = 60.0) -> BackgroundJob:
        task = self._tasks.get(job_id)
        if task is not None:
            await asyncio.wait_for(task, timeout=timeout)
            latest = self.store.get(job_id)
            if latest is None:
                raise KeyError(job_id)
            return latest
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            job = self.store.get(job_id)
            if job is None:
                raise KeyError(job_id)
            if job.status in TERMINAL_JOB_STATUSES:
                return job
            if loop.time() >= deadline:
                raise TimeoutError(f"Timed out waiting for job {job_id}.")
            await asyncio.sleep(0.05)

    async def cancel(self, job_id: str) -> BackgroundJob | None:
        updated, changed = self.store.request_cancel(job_id)
        if updated is None:
            return None
        if changed:
            await self._emit("job.cancelled", updated)
        task = self._tasks.get(job_id)
        if task is not None and not task.done():
            task.cancel()
        return updated

    def get(self, job_id: str) -> BackgroundJob | None:
        return self.store.get(job_id)

    def list_all(self, *, owner_id: str | None = None) -> list[BackgroundJob]:
        return self.store.list_all(owner_id=owner_id)

    def list_recoverable(self) -> list[BackgroundJob]:
        return [
            j for j in self.store.list_all() if j.status in ("queued", "running")
        ]
