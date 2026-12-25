"""Nexus OS — Optional Celery adapter for durable background jobs.

Celery is imported lazily so local/test environments do not require the
dependency or a broker. Configure the broker via ``CELERY_BROKER_URL``
(Redis or RabbitMQ); job records remain in the shared durable job store.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any

from apps.worker.workflows.background_jobs import BackgroundJobQueue
from apps.worker.workflows.factory_job_runner import run_factory_job

celery_app: Any = None


def get_celery_app() -> Any:
    """Create and cache the Celery application on first opt-in use."""
    global celery_app
    if celery_app is not None:
        return celery_app
    from celery import Celery  # type: ignore[import-not-found]

    app = Celery(
        "nexus",
        broker=os.environ.get("CELERY_BROKER_URL", "redis://localhost:6379/0"),
    )
    app.conf.task_always_eager = (
        os.environ.get("CELERY_TASK_ALWAYS_EAGER", "false").lower() == "true"
    )
    app.conf.task_default_queue = "nexus.jobs"
    app.task(name="nexus.jobs.run")(run_job_task)
    celery_app = app
    return app


async def _run_job_async(job_id: str) -> dict | None:
    queue = BackgroundJobQueue(default_dispatcher="worker")
    queue.register_handler("software_factory", run_factory_job)
    job = await queue.run_job(job_id)
    return job.model_dump(mode="json") if job is not None else None


def run_job_task(job_id: str) -> dict | None:
    return asyncio.run(_run_job_async(job_id))


def dispatch_job(job_id: str) -> None:
    """Send a persisted job id to the configured Celery queue."""
    app = get_celery_app()
    task = app.tasks.get("nexus.jobs.run")
    if task is None:
        task = app.task(name="nexus.jobs.run")(run_job_task)
    task.delay(job_id)
