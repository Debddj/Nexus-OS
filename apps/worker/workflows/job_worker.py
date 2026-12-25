"""Nexus OS — Standalone background job worker process.

Run with::

    python -m apps.worker.workflows.job_worker

The worker polls the shared durable job store, claims queued jobs atomically,
recovers expired leases from crashed workers, and executes registered handlers.
"""

from __future__ import annotations

import asyncio
import logging
from uuid import uuid4

from apps.worker.workflows.background_jobs import BackgroundJobQueue
from apps.worker.workflows.factory_job_runner import run_factory_job

logger = logging.getLogger("nexus.job_worker")


def build_worker_queue(*, lease_seconds: float = 120.0) -> BackgroundJobQueue:
    """Create a queue instance configured with all cross-process job handlers."""
    queue = BackgroundJobQueue(
        worker_id=f"worker_proc_{uuid4().hex[:8]}",
        lease_seconds=lease_seconds,
        default_dispatcher="worker",
    )
    queue.register_handler("software_factory", run_factory_job)
    return queue


async def run_worker(*, poll_interval: float = 0.5) -> None:
    queue = build_worker_queue()
    recovered = queue.recover_stale_jobs()
    if recovered:
        logger.info("Recovered %d stale background job(s).", len(recovered))
    stale_workers = queue.recover_stale_workers(
        stale_after_seconds=max(300.0, queue.lease_seconds * 3)
    )
    if stale_workers:
        logger.info("Marked %d stale worker(s) offline.", len(stale_workers))
    try:
        while True:
            queue.heartbeat_worker(current_job_id=None, status="online")
            queue.recover_stale_jobs()
            job = await queue.run_next()
            if job is None:
                await asyncio.sleep(poll_interval)
    finally:
        queue.worker_registry.unregister(queue.worker_id)


def main() -> None:  # pragma: no cover - process entrypoint
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(run_worker())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":  # pragma: no cover
    main()
