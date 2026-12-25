"""Nexus OS — Durable Background Job Queue & Worker (Phase 5.5 Stage 9).

Job state is persisted in a cross-process store (SQLite WAL by default) so the
API and worker processes observe the same jobs and restarts do not lose work.
Jobs can be dispatched locally (same process), to an external queue worker, or
to Celery when configured.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from apps.worker.workflows.job_store import (
    TERMINAL_JOB_STATUSES,
    BackgroundJob,
    InMemoryJobStore,
    InMemoryWorkerRegistry,
    JobStore,
    SQLiteJobStore,
    SQLiteWorkerRegistry,
    WorkerRecord,
    WorkerRegistry,
)

JobHandlerFn = Callable[[BackgroundJob], Awaitable[dict[str, Any]]]
JobEventFn = Callable[[str, BackgroundJob], Awaitable[None]]

__all__ = [
    "BackgroundJob",
    "BackgroundJobQueue",
    "InMemoryJobStore",
    "InMemoryWorkerRegistry",
    "JobEventFn",
    "JobHandlerFn",
    "JobStore",
    "SQLiteJobStore",
    "SQLiteWorkerRegistry",
    "WorkerRecord",
    "WorkerRegistry",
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
        worker_registry: WorkerRegistry | None = None,
        queue_name: str = "default",
        capabilities: list[str] | None = None,
    ) -> None:
        self.store: JobStore = store if store is not None else SQLiteJobStore()
        self.event_callback = event_callback
        self.worker_id = worker_id or f"worker_{uuid4().hex[:8]}"
        self.lease_seconds = lease_seconds
        self.default_dispatcher = default_dispatcher or _default_dispatcher()
        self.max_retries = max_retries
        self.queue_name = queue_name
        self.capabilities = list(capabilities or [])
        if worker_registry is not None:
            self.worker_registry: WorkerRegistry = worker_registry
        elif isinstance(self.store, SQLiteJobStore):
            self.worker_registry = SQLiteWorkerRegistry(self.store.path)
        else:
            self.worker_registry = InMemoryWorkerRegistry()
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._handlers: dict[str, JobHandlerFn] = {}
        self.worker_registry.register(
            self.worker_id,
            queue=self.queue_name,
            capabilities=self.capabilities,
            metadata={"lease_seconds": self.lease_seconds},
        )

    def register_handler(self, job_type: str, handler: JobHandlerFn) -> None:
        self._handlers[job_type] = handler

    async def _emit(self, event_type: str, job: BackgroundJob) -> None:
        if self.event_callback is not None:
            await self.event_callback(event_type, job)

    def register_worker(self) -> WorkerRecord:
        """Register (or re-register) this queue's worker id in the durable registry."""
        return self.worker_registry.register(
            self.worker_id,
            queue=self.queue_name,
            capabilities=self.capabilities,
            metadata={"lease_seconds": self.lease_seconds},
        )

    def heartbeat_worker(
        self,
        *,
        current_job_id: Any = None,
        status: str | None = "online",
    ) -> WorkerRecord | None:
        return self.worker_registry.heartbeat(
            self.worker_id,
            current_job_id=current_job_id,
            status=status,
        )

    def recover_stale_workers(
        self, *, stale_after_seconds: float, now: datetime | None = None
    ) -> list[WorkerRecord]:
        return self.worker_registry.mark_stale(
            stale_after_seconds=stale_after_seconds, now=now
        )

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

                dispatch_job(job.job_id)
            except ImportError as exc:  # pragma: no cover - optional dependency
                raise RuntimeError(
                    "Celery dispatch requested but celery is not installed."
                ) from exc
        elif mode in ("worker", "queue"):
            # Persisted as queued; an external worker process claims it.
            pass
        else:
            raise ValueError(f"Unknown job dispatcher '{mode}'.")
        return job

    def _schedule_local(self, job_id: str, handler: JobHandlerFn) -> None:
        task = asyncio.create_task(
            self._run_job(job_id, handler), name=f"nexus-{job_id}"
        )
        self._tasks[job_id] = task
        task.add_done_callback(
            lambda finished, jid=job_id: self._forget_task(jid, finished)
        )

    def _forget_task(self, job_id: str, task: asyncio.Task[None]) -> None:
        if self._tasks.get(job_id) is task:
            self._tasks.pop(job_id, None)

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
            self.worker_registry.heartbeat(
                self.worker_id, current_job_id=job_id, status="busy"
            )

    async def _execute_claimed(self, claimed: BackgroundJob, handler: JobHandlerFn) -> BackgroundJob:
        job_id = claimed.job_id
        self.worker_registry.heartbeat(
            self.worker_id, current_job_id=job_id, status="busy"
        )
        await self._emit("job.started", claimed)
        lease_task = asyncio.create_task(self._heartbeat(job_id))
        try:
            result = await handler(claimed)
            latest = self.store.get(job_id) or claimed
            if latest.status == "cancelled" or latest.cancel_requested:
                return latest
            now = _utc_now()
            done = latest.model_copy(
                update={
                    "status": "completed",
                    "result": result,
                    "error": None,
                    "progress": 1.0,
                    "progress_message": "completed",
                    "completed_at": now,
                    "last_heartbeat_at": now,
                    "updated_at": now,
                    "lease_expires_at": None,
                }
            )
            self.store.update(done)
            await self._emit("job.completed", done)
            return done
        except asyncio.CancelledError:
            latest = self.store.get(job_id) or claimed
            if latest.status not in TERMINAL_JOB_STATUSES:
                now = _utc_now()
                cancelled = latest.model_copy(
                    update={
                        "status": "cancelled",
                        "error": "Job cancelled.",
                        "cancel_requested": True,
                        "progress_message": "cancelled",
                        "completed_at": now,
                        "updated_at": now,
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
            now = _utc_now()
            failed = latest.model_copy(
                update={
                    "status": "failed",
                    "error": str(exc),
                    "progress_message": f"failed: {str(exc)[:200]}",
                    "completed_at": now,
                    "updated_at": now,
                    "lease_expires_at": None,
                }
            )
            self.store.update(failed)
            await self._emit("job.failed", failed)
            return failed
        finally:
            lease_task.cancel()
            self.worker_registry.heartbeat(
                self.worker_id, current_job_id=None, status="online"
            )
            self._tasks.pop(job_id, None)

    async def _fail_missing_handler(self, claimed: BackgroundJob) -> BackgroundJob:
        now = _utc_now()
        failed = claimed.model_copy(
            update={
                "status": "failed",
                "error": f"No handler registered for job_type '{claimed.job_type}'.",
                "progress_message": "failed: no handler registered",
                "completed_at": now,
                "updated_at": now,
                "lease_expires_at": None,
            }
        )
        self.store.update(failed)
        await self._emit("job.failed", failed)
        return failed

    async def update_progress(
        self,
        job_id: str,
        progress: float,
        *,
        message: str | None = None,
    ) -> BackgroundJob:
        """Persist job progress and emit a ``job.progress`` streaming event."""
        value = float(progress)
        if value < 0.0 or value > 1.0:
            raise ValueError("Job progress must be between 0.0 and 1.0.")
        job = self.store.get(job_id)
        if job is None:
            raise KeyError(job_id)
        if job.status in TERMINAL_JOB_STATUSES:
            return job
        now = _utc_now()
        updated = job.model_copy(
            update={
                "progress": value,
                "progress_message": message if message is not None else job.progress_message,
                "last_heartbeat_at": now,
                "updated_at": now,
            }
        )
        self.store.update(updated)
        await self._emit("job.progress", updated)
        return updated

    async def stream(
        self,
        job_id: str,
        *,
        timeout: float = 60.0,
        poll_interval: float = 0.05,
    ) -> AsyncIterator[BackgroundJob]:
        """Yield progress/state snapshots for a job until it reaches a terminal state."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        last_key: tuple[Any, ...] | None = None
        while True:
            job = self.store.get(job_id)
            if job is None:
                raise KeyError(job_id)
            key = (job.status, job.progress, job.progress_message, job.updated_at)
            if key != last_key:
                last_key = key
                yield job
            if job.status in TERMINAL_JOB_STATUSES:
                return
            if loop.time() >= deadline:
                raise TimeoutError(f"Timed out streaming job {job_id}.")
            await asyncio.sleep(poll_interval)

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
            try:
                await asyncio.wait_for(task, timeout=timeout)
            except asyncio.CancelledError:
                latest = self.store.get(job_id)
                if (
                    task.cancelled()
                    and latest is not None
                    and latest.status in TERMINAL_JOB_STATUSES
                    and latest.cancel_requested
                ):
                    return latest
                raise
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
