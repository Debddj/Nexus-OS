"""Nexus OS — Background Factory Job Queue & Worker (Phase 5.5 Stage 9)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class BackgroundJob(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(default_factory=lambda: f"job_{uuid4().hex[:12]}")
    job_type: str = "software_factory"
    owner_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    status: str = "queued"  # queued | running | completed | failed | cancelled
    result: dict[str, Any] | None = None
    error: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


JobHandlerFn = Callable[[BackgroundJob], Awaitable[dict[str, Any]]]
JobEventFn = Callable[[str, BackgroundJob], Awaitable[None]]


class BackgroundJobQueue:
    """Async background worker queue supporting enqueue, live events, cancellation, and recovery."""

    def __init__(self, *, event_callback: JobEventFn | None = None) -> None:
        self._jobs: dict[str, BackgroundJob] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self.event_callback = event_callback

    async def _emit(self, event_type: str, job: BackgroundJob) -> None:
        if self.event_callback is not None:
            await self.event_callback(event_type, job)

    async def enqueue(
        self,
        *,
        job_type: str,
        payload: dict[str, Any],
        handler: JobHandlerFn,
        owner_id: str | None = None,
    ) -> BackgroundJob:
        job = BackgroundJob(job_type=job_type, owner_id=owner_id, payload=payload, status="queued")
        self._jobs[job.job_id] = job
        await self._emit("job.queued", job)

        async def _runner() -> None:
            current = self._jobs[job.job_id]
            if current.status == "cancelled":
                return
            current = current.model_copy(update={"status": "running", "updated_at": datetime.now(UTC)})
            self._jobs[job.job_id] = current
            await self._emit("job.started", current)
            try:
                result = await handler(current)
                latest = self._jobs[job.job_id]
                if latest.status == "cancelled":
                    return
                done = latest.model_copy(
                    update={"status": "completed", "result": result, "updated_at": datetime.now(UTC)}
                )
                self._jobs[job.job_id] = done
                await self._emit("job.completed", done)
            except asyncio.CancelledError:
                cancelled = self._jobs[job.job_id].model_copy(
                    update={"status": "cancelled", "updated_at": datetime.now(UTC)}
                )
                self._jobs[job.job_id] = cancelled
                await self._emit("job.cancelled", cancelled)
            except Exception as exc:
                failed = self._jobs[job.job_id].model_copy(
                    update={"status": "failed", "error": str(exc), "updated_at": datetime.now(UTC)}
                )
                self._jobs[job.job_id] = failed
                await self._emit("job.failed", failed)

        self._tasks[job.job_id] = asyncio.create_task(_runner(), name=f"nexus-{job.job_id}")
        return job

    async def wait_for(self, job_id: str, *, timeout: float = 60.0) -> BackgroundJob:
        task = self._tasks.get(job_id)
        if task is not None:
            await asyncio.wait_for(task, timeout=timeout)
        return self._jobs[job_id]

    async def cancel(self, job_id: str) -> BackgroundJob | None:
        job = self._jobs.get(job_id)
        if job is None:
            return None
        if job.status in ("completed", "failed", "cancelled"):
            return job
        updated = job.model_copy(update={"status": "cancelled", "updated_at": datetime.now(UTC)})
        self._jobs[job_id] = updated
        task = self._tasks.get(job_id)
        if task is not None and not task.done():
            task.cancel()
        await self._emit("job.cancelled", updated)
        return updated

    def get(self, job_id: str) -> BackgroundJob | None:
        return self._jobs.get(job_id)

    def list_all(self, *, owner_id: str | None = None) -> list[BackgroundJob]:
        items = list(self._jobs.values())
        if owner_id is not None:
            items = [j for j in items if j.owner_id == owner_id]
        items.sort(key=lambda j: j.created_at, reverse=True)
        return items

    def list_recoverable(self) -> list[BackgroundJob]:
        return [j for j in self._jobs.values() if j.status in ("queued", "running")]
