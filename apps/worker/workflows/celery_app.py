"""Nexus OS — Optional Celery adapter for durable background jobs.

Celery is imported lazily by callers that opt into ``NEXUS_JOB_DISPATCH=celery``
so local/test environments do not require a broker. Configure the broker via
``CELERY_BROKER_URL`` (Redis or RabbitMQ); job records remain in the shared
durable job store.
"""

from __future__ import annotations

import asyncio
import os

from celery import Celery  # type: ignore[import-not-found]

from apps.worker.workflows.background_jobs import BackgroundJobQueue
from apps.worker.workflows.factory_job_runner import run_factory_job

celery_app = Celery(
    "nexus",
    broker=os.environ.get("CELERY_BROKER_URL", "redis://localhost:6379/0"),
)
celery_app.conf.task_always_eager = (
    os.environ.get("CELERY_TASK_ALWAYS_EAGER", "false").lower() == "true"
)
celery_app.conf.task_default_queue = "nexus.jobs"


async def _run_job_async(job_id: str) -> dict | None:
    queue = BackgroundJobQueue(default_dispatcher="worker")
    queue.register_handler("software_factory", run_factory_job)
    job = await queue.run_job(job_id)
    return job.model_dump(mode="json") if job is not None else None


@celery_app.task(name="nexus.jobs.run")
def run_job_task(job_id: str) -> dict | None:
    return asyncio.run(_run_job_async(job_id))


def dispatch_job(job_id: str) -> None:
    """Send a persisted job id to the Celery queue."""
    run_job_task.delay(job_id)
