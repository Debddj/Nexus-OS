"""Phase 6.5 Stage 6 — Durable background jobs and worker reliability.

Covers SQLite job store persistence/atomic claims/lease recovery, worker registry
registration/heartbeats/staleness, local execution with progress events and
streaming, cancellation before and during execution, failure reporting,
dispatcher modes, and the optional Celery adapter without requiring Celery.
"""

from __future__ import annotations

import asyncio
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from apps.worker.workflows.background_jobs import BackgroundJobQueue
from apps.worker.workflows.job_store import (
    BackgroundJob,
    InMemoryJobStore,
    InMemoryWorkerRegistry,
    SQLiteJobStore,
    SQLiteWorkerRegistry,
)


def test_sqlite_job_store_cross_instance_claim_cancel_and_expiry(tmp_path: Path) -> None:
    db_path = tmp_path / "jobs.db"
    store1 = SQLiteJobStore(db_path)
    store2 = SQLiteJobStore(db_path)

    job_a = BackgroundJob(
        job_id="job-a",
        job_type="demo",
        owner_id="u1",
        payload={"n": 1},
        max_retries=1,
    )
    job_b = BackgroundJob(
        job_id="job-b",
        job_type="demo",
        owner_id="u2",
        payload={"n": 2},
        max_retries=0,
    )
    store1.create(job_a)
    store1.create(job_b)

    loaded = store2.get("job-a")
    assert loaded is not None
    assert loaded.payload == {"n": 1}
    assert loaded.owner_id == "u1"
    assert loaded.status == "queued"
    assert store2.get("missing") is None
    assert [j.job_id for j in store2.list_all(owner_id="u1")] == ["job-a"]
    assert [j.job_id for j in store2.list_all(owner_id="u2")] == ["job-b"]
    assert {j.job_id for j in store2.list_all()} == {"job-a", "job-b"}

    # Atomic claim is visible across store instances; a second claim fails.
    claimed = store1.claim("job-a", "worker-a", lease_seconds=30.0)
    assert claimed is not None
    assert claimed.status == "running"
    assert claimed.claimed_by == "worker-a"
    assert claimed.attempts == 1
    assert claimed.started_at is not None
    assert claimed.last_heartbeat_at is not None
    assert claimed.lease_expires_at is not None
    assert claimed.lease_expires_at > datetime.now(UTC)
    assert store2.get("job-a").status == "running"
    assert store2.claim("job-a", "worker-b", lease_seconds=30.0) is None
    assert store1.claim("missing", "worker-a", lease_seconds=30.0) is None

    assert store1.renew_lease("job-a", "worker-b", lease_seconds=30.0) is False
    assert store2.renew_lease("job-a", "worker-a", lease_seconds=30.0) is True
    assert store1.renew_lease("missing", "worker-a", lease_seconds=30.0) is False

    next_claimed = store2.claim_next("worker-b", lease_seconds=30.0)
    assert next_claimed is not None and next_claimed.job_id == "job-b"
    assert next_claimed.attempts == 1
    assert store1.claim_next("worker-c", lease_seconds=30.0) is None

    assert store2.request_cancel("missing") == (None, False)
    cancelled, changed = store1.request_cancel("job-a")
    assert changed is True and cancelled is not None
    assert cancelled.status == "cancelled"
    assert cancelled.cancel_requested is True
    assert cancelled.completed_at is not None
    assert cancelled.lease_expires_at is None
    assert cancelled.progress_message == "cancelled"
    assert store2.get("job-a").status == "cancelled"
    again, changed_again = store2.request_cancel("job-a")
    assert changed_again is False and again.status == "cancelled"
    assert store1.renew_lease("job-a", "worker-a", lease_seconds=30.0) is False

    # Lease expiry recovery: requeue while attempts remain, fail when exhausted.
    now = datetime.now(UTC)
    expired_retry = BackgroundJob(
        job_id="job-expired-retry",
        job_type="demo",
        status="running",
        claimed_by="dead-worker",
        attempts=1,
        max_retries=1,
        progress=0.4,
        progress_message="halfway",
        started_at=now - timedelta(seconds=10),
        lease_expires_at=now - timedelta(seconds=1),
        updated_at=now - timedelta(seconds=10),
    )
    expired_fail = BackgroundJob(
        job_id="job-expired-fail",
        job_type="demo",
        status="running",
        claimed_by="dead-worker",
        attempts=1,
        max_retries=0,
        started_at=now - timedelta(seconds=10),
        lease_expires_at=now - timedelta(seconds=1),
        updated_at=now - timedelta(seconds=10),
    )
    fresh_running = BackgroundJob(
        job_id="job-fresh",
        job_type="demo",
        status="running",
        claimed_by="live-worker",
        attempts=1,
        max_retries=0,
        lease_expires_at=now + timedelta(seconds=60),
    )
    for item in (expired_retry, expired_fail, fresh_running):
        store1.create(item)

    recovered = store2.recover_expired_leases(now=now)
    by_id = {j.job_id: j for j in recovered}
    assert set(by_id) == {"job-expired-retry", "job-expired-fail"}
    requeued = by_id["job-expired-retry"]
    assert requeued.status == "queued"
    assert requeued.claimed_by is None
    assert requeued.lease_expires_at is None
    assert requeued.progress == 0.0
    assert requeued.progress_message == "requeued after worker lease expiry"
    assert requeued.error == "Worker lease expired; job requeued."
    failed = by_id["job-expired-fail"]
    assert failed.status == "failed"
    assert failed.claimed_by is None
    assert failed.completed_at == now
    assert failed.error == "Worker lease expired; job marked failed."
    assert store1.get("job-fresh").status == "running"
    assert store1.recover_expired_leases(now=now) == []

    fresh = SQLiteJobStore(db_path)
    assert fresh.get("job-expired-retry").status == "queued"
    assert fresh.get("job-expired-fail").status == "failed"

    # In-memory store parity for claims, cancellation, and recovery.
    memory = InMemoryJobStore()
    mem_job = BackgroundJob(job_id="job-mem", job_type="demo", max_retries=0)
    memory.create(mem_job)
    with pytest.raises(ValueError):
        memory.create(mem_job)
    mem_claim = memory.claim("job-mem", "worker-m", lease_seconds=30.0)
    assert mem_claim is not None and mem_claim.attempts == 1
    assert memory.claim("job-mem", "other", lease_seconds=30.0) is None
    assert memory.renew_lease("job-mem", "worker-m", lease_seconds=30.0) is True
    assert memory.renew_lease("job-mem", "other", lease_seconds=30.0) is False
    assert memory.request_cancel("job-mem")[0].status == "cancelled"
    assert memory.recover_expired_leases(now=now) == []

    store1.close()
    store2.close()
    fresh.close()


def test_sqlite_worker_registry_persists_heartbeats_and_staleness(tmp_path: Path) -> None:
    db_path = tmp_path / "jobs.db"
    registry1 = SQLiteWorkerRegistry(db_path)
    registry2 = SQLiteWorkerRegistry(db_path)

    registered = registry1.register(
        "worker-1",
        queue="factory",
        capabilities=["software_factory"],
        metadata={"region": "local"},
    )
    assert registered.status == "online"
    assert registered.queue == "factory"
    assert registered.capabilities == ["software_factory"]
    assert registered.metadata == {"region": "local"}

    fresh = registry2.get("worker-1")
    assert fresh is not None
    assert fresh.queue == "factory"
    assert fresh.capabilities == ["software_factory"]
    assert fresh.metadata == {"region": "local"}
    assert fresh.registered_at.tzinfo is not None
    assert registry2.get("missing") is None
    assert [w.worker_id for w in registry2.list_workers()] == ["worker-1"]

    busy = registry2.heartbeat("worker-1", current_job_id="job-1", status="busy")
    assert busy is not None
    assert busy.current_job_id == "job-1"
    assert busy.status == "busy"
    assert registry1.get("worker-1").status == "busy"
    assert registry1.heartbeat("missing", status="busy") is None
    assert [w.worker_id for w in registry1.list_workers(status="busy")] == ["worker-1"]
    assert registry1.list_workers(status="online") == []

    # Anonymous heartbeat preserves the current job id.
    kept = registry1.heartbeat("worker-1")
    assert kept.current_job_id == "job-1"

    # Re-registering resets transient state and status.
    reregistered = registry1.register("worker-1", queue="factory")
    assert reregistered.status == "online"
    assert reregistered.current_job_id is None

    assert registry1.unregister("missing") is False
    assert registry2.unregister("worker-1") is True
    assert registry1.get("worker-1").status == "offline"

    registry1.register("worker-2", queue="factory")
    future = datetime.now(UTC) + timedelta(seconds=120)
    marked = registry1.mark_stale(stale_after_seconds=60.0, now=future)
    assert [w.worker_id for w in marked] == ["worker-2"]
    assert marked[0].status == "stale"
    assert marked[0].current_job_id is None
    assert registry2.get("worker-2").status == "stale"
    assert registry2.get("worker-1").status == "offline"
    # Stale discovery is idempotent and offline workers remain offline.
    assert registry1.mark_stale(stale_after_seconds=60.0, now=future) == []

    registry1.register("worker-3")
    assert (
        registry1.mark_stale(stale_after_seconds=3600.0, now=datetime.now(UTC)) == []
    )
    assert registry1.get("worker-3").status == "online"

    memory = InMemoryWorkerRegistry()
    mem = memory.register("mem-1", queue="q", capabilities=["a"], metadata={"k": "v"})
    assert mem.status == "online"
    mem_hb = memory.heartbeat("mem-1", current_job_id="j", status="busy")
    assert mem_hb.current_job_id == "j" and mem_hb.status == "busy"
    assert memory.heartbeat("missing") is None
    mem_stale = memory.mark_stale(stale_after_seconds=60.0, now=future)
    assert [w.worker_id for w in mem_stale] == ["mem-1"]
    assert mem_stale[0].status == "stale"
    assert memory.unregister("missing") is False
    assert memory.unregister("mem-1") is True
    assert memory.get("mem-1").status == "offline"

    registry1.close()
    registry2.close()


@pytest.mark.asyncio
async def test_background_queue_progress_stream_events_and_failure(tmp_path: Path) -> None:
    db_path = tmp_path / "jobs.db"
    store = SQLiteJobStore(db_path)
    events: list[tuple[str, str, str, float]] = []

    async def on_event(kind: str, job: BackgroundJob) -> None:
        events.append((kind, job.job_id, job.status, job.progress))

    queue = BackgroundJobQueue(
        store=store,
        worker_id="worker-local",
        lease_seconds=30.0,
        event_callback=on_event,
    )
    started = asyncio.Event()
    release = asyncio.Event()

    async def progressive(job: BackgroundJob) -> dict[str, Any]:
        started.set()
        await queue.update_progress(job.job_id, 0.25, message="quarter")
        await queue.update_progress(job.job_id, 0.75, message="three quarters")
        await release.wait()
        return {"value": job.payload["value"]}

    queue.register_handler("progressive", progressive)
    job = await queue.enqueue(
        job_type="progressive", payload={"value": 7}, owner_id="u1"
    )
    assert job.status == "queued"
    await asyncio.wait_for(started.wait(), timeout=2.0)

    for _ in range(200):
        current = queue.get(job.job_id)
        if current is not None and current.progress == 0.75:
            break
        await asyncio.sleep(0.01)
    current = queue.get(job.job_id)
    assert current is not None
    assert current.status == "running"
    assert current.claimed_by == "worker-local"
    assert current.attempts == 1
    assert current.progress == 0.75
    assert current.progress_message == "three quarters"
    assert current.started_at is not None
    assert current.last_heartbeat_at is not None
    assert current.lease_expires_at is not None
    assert queue.worker_registry.get("worker-local").status == "busy"
    assert queue.worker_registry.get("worker-local").current_job_id == job.job_id

    streamed: list[tuple[str, float, str | None]] = []
    saw_running = asyncio.Event()

    async def collect_stream() -> None:
        async for snapshot in queue.stream(
            job.job_id, timeout=5.0, poll_interval=0.01
        ):
            streamed.append(
                (snapshot.status, snapshot.progress, snapshot.progress_message)
            )
            if snapshot.status == "running":
                saw_running.set()

    stream_task = asyncio.create_task(collect_stream())
    await asyncio.wait_for(saw_running.wait(), timeout=2.0)
    release.set()

    done = await asyncio.wait_for(
        queue.wait_for(job.job_id, timeout=3.0), timeout=4.0
    )
    await asyncio.wait_for(stream_task, timeout=2.0)
    assert done.status == "completed"
    assert done.result == {"value": 7}
    assert done.progress == 1.0
    assert done.progress_message == "completed"
    assert done.completed_at is not None
    assert done.lease_expires_at is None
    assert done.progress >= 1.0
    assert any(
        status == "running" and progress == 0.75
        for status, progress, _ in streamed
    )
    assert streamed[-1][0] == "completed" and streamed[-1][1] == 1.0
    assert queue.worker_registry.get("worker-local").status == "online"
    assert queue.worker_registry.get("worker-local").current_job_id is None

    kinds = [event[0] for event in events]
    assert kinds[0] == "job.queued"
    assert "job.started" in kinds
    assert kinds.count("job.progress") == 2
    assert kinds[-1] == "job.completed"
    assert all(event[1] == job.job_id for event in events)

    # Progress updates on terminal jobs are ignored and not re-emitted.
    before = len(events)
    terminal = await queue.update_progress(job.job_id, 0.5, message="ignored")
    assert terminal.progress == 1.0 and terminal.progress_message == "completed"
    assert len(events) == before
    with pytest.raises(ValueError):
        await queue.update_progress(job.job_id, 1.01)
    with pytest.raises(ValueError):
        await queue.update_progress(job.job_id, -0.01)
    with pytest.raises(KeyError):
        await queue.update_progress("job-missing", 0.5)

    async def failing(job: BackgroundJob) -> dict[str, Any]:
        await queue.update_progress(job.job_id, 0.5, message="about to fail")
        raise RuntimeError("handler boom")

    queue.register_handler("failing", failing)
    failing_job = await queue.enqueue(job_type="failing", payload={})
    failed = await asyncio.wait_for(
        queue.wait_for(failing_job.job_id, timeout=2.0), timeout=3.0
    )
    assert failed.status == "failed"
    assert failed.error == "handler boom"
    assert failed.progress_message == "failed: handler boom"
    assert failed.completed_at is not None
    assert failed.lease_expires_at is None
    assert events[-1][0] == "job.failed"
    assert events[-1][1] == failing_job.job_id

    # Streaming a queued job that never runs times out; missing ids raise.
    parked = await queue.enqueue(
        job_type="parked", payload={}, dispatcher="worker"
    )
    with pytest.raises(TimeoutError):
        async for _ in queue.stream(
            parked.job_id, timeout=0.03, poll_interval=0.01
        ):
            pass
    with pytest.raises(TimeoutError):
        await queue.wait_for(parked.job_id, timeout=0.03)
    with pytest.raises(KeyError):
        async for _ in queue.stream("job-missing", timeout=0.1):
            pass
    with pytest.raises(KeyError):
        await queue.wait_for("job-missing", timeout=0.1)

    store.close()


@pytest.mark.asyncio
async def test_background_queue_cancellation_before_and_during_execution(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "jobs.db"
    store = SQLiteJobStore(db_path)
    events: list[tuple[str, str]] = []

    async def on_event(kind: str, job: BackgroundJob) -> None:
        events.append((kind, job.job_id))

    queue = BackgroundJobQueue(
        store=store, worker_id="worker-cancel", event_callback=on_event
    )

    # Cancelling a persisted queued job skips assignment to a worker.
    queued = await queue.enqueue(
        job_type="deferred", payload={"x": 1}, dispatcher="worker"
    )
    cancelled = await queue.cancel(queued.job_id)
    assert cancelled is not None
    assert cancelled.status == "cancelled"
    assert cancelled.cancel_requested is True
    assert cancelled.completed_at is not None
    assert cancelled.progress_message == "cancelled"
    assert events[-1] == ("job.cancelled", queued.job_id)
    assert [m.job_id for m in queue.list_recoverable()] == []
    again = await queue.cancel(queued.job_id)
    assert again.status == "cancelled"
    assert [kind for kind, _ in events].count("job.cancelled") == 1
    assert await queue.run_next() is None
    specific = await queue.run_job(queued.job_id)
    assert specific is not None and specific.status == "cancelled"
    terminal = await asyncio.wait_for(
        queue.wait_for(queued.job_id, timeout=1.0), timeout=2.0
    )
    assert terminal.status == "cancelled"
    streamed = [
        snapshot async for snapshot in queue.stream(queued.job_id, timeout=1.0)
    ]
    assert [s.status for s in streamed] == ["cancelled"]
    assert await queue.cancel("missing-job") is None

    # Cancelling a local job before its scheduled task starts never invokes it.
    invoked = False

    async def should_not_run(_job: BackgroundJob) -> dict[str, Any]:
        nonlocal invoked
        invoked = True
        return {"ok": True}

    queued_local = await queue.enqueue(
        job_type="never", payload={}, handler=should_not_run, dispatcher="local"
    )
    before_local_cancel = len(events)
    cancelled_local = await queue.cancel(queued_local.job_id)
    assert cancelled_local.status == "cancelled"
    await asyncio.sleep(0)
    assert invoked is False
    assert store.get(queued_local.job_id).status == "cancelled"
    cancelled_events = [
        event
        for event in events[before_local_cancel:]
        if event == ("job.cancelled", queued_local.job_id)
    ]
    assert len(cancelled_events) == 1
    awaited_local = await asyncio.wait_for(
        queue.wait_for(queued_local.job_id, timeout=1.0), timeout=2.0
    )
    assert awaited_local.status == "cancelled"

    # Cancelling an active local task propagates task cancellation.
    started = asyncio.Event()

    async def blocking(_job: BackgroundJob) -> dict[str, Any]:
        started.set()
        await asyncio.sleep(30.0)
        return {"ok": True}

    active_job = await queue.enqueue(
        job_type="blocking", payload={}, handler=blocking, dispatcher="local"
    )
    await asyncio.wait_for(started.wait(), timeout=2.0)
    task = queue._tasks[active_job.job_id]
    active_before = len(events)
    active_cancelled = await queue.cancel(active_job.job_id)
    assert active_cancelled is not None
    assert active_cancelled.status == "cancelled"
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=2.0)
    assert store.get(active_job.job_id).status == "cancelled"
    assert store.get(active_job.job_id).cancel_requested is True
    active_events = [
        event
        for event in events[active_before:]
        if event[1] == active_job.job_id
    ]
    assert active_events == [("job.cancelled", active_job.job_id)]
    settled = await asyncio.wait_for(
        queue.wait_for(active_job.job_id, timeout=1.0), timeout=2.0
    )
    assert settled.status == "cancelled"

    store.close()


@pytest.mark.asyncio
async def test_background_queue_dispatchers_worker_builder_and_celery_adapter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "jobs.db"
    store = SQLiteJobStore(db_path)
    queue = BackgroundJobQueue(store=store, worker_id="worker-dispatch")

    with pytest.raises(ValueError, match="No handler"):
        await queue.enqueue(job_type="missing", payload={})
    with pytest.raises(ValueError, match="Unknown job dispatcher"):
        await queue.enqueue(
            job_type="bad-mode",
            payload={},
            handler=lambda _job: None,
            dispatcher="bogus",
        )

    worker_job = await queue.enqueue(
        job_type="external", payload={"k": 1}, dispatcher="worker"
    )
    queue_job = await queue.enqueue(
        job_type="external", payload={"k": 2}, dispatcher="queue"
    )
    assert worker_job.status == "queued"
    assert queue_job.status == "queued"
    assert {worker_job.job_id, queue_job.job_id} <= {
        j.job_id for j in queue.list_recoverable()
    }

    # Environment default dispatcher persists jobs without local execution.
    monkeypatch.setenv("NEXUS_JOB_DISPATCH", "QUEUE")
    env_store = SQLiteJobStore(db_path)
    env_queue = BackgroundJobQueue(store=env_store, worker_id="worker-env")
    assert env_queue.default_dispatcher == "queue"
    env_job = await env_queue.enqueue(job_type="external", payload={})
    assert env_job.status == "queued"
    assert env_queue.get(env_job.job_id).status == "queued"

    # Optional Celery dispatch: absent dependency becomes a clear RuntimeError
    # and the job record remains persisted for inspection/retry.
    import apps.worker.workflows.celery_app as celery_module

    monkeypatch.setattr(celery_module, "celery_app", None)
    monkeypatch.setitem(sys.modules, "celery", None)
    before = len(store.list_all())
    with pytest.raises(
        RuntimeError,
        match="Celery dispatch requested but celery is not installed",
    ):
        await queue.enqueue(
            job_type="celery_job", payload={}, dispatcher="celery"
        )
    after = store.list_all()
    assert len(after) == before + 1
    persisted = next(j for j in after if j.job_type == "celery_job")
    assert persisted.status == "queued"
    assert persisted.payload == {}

    # Successful dispatch path delegates to the Celery task delay call.
    dispatched: list[str] = []

    class _FakeTask:
        def delay(self, job_id: str) -> None:
            dispatched.append(job_id)

    fake_app = SimpleNamespace(tasks={"nexus.jobs.run": _FakeTask()})
    monkeypatch.setattr(celery_module, "get_celery_app", lambda: fake_app)
    celery_module.dispatch_job("job-celery")
    assert dispatched == ["job-celery"]

    # Standalone worker builder configures a worker-dispatched queue with the
    # software factory handler and durable worker registration.
    worker_db = tmp_path / "worker-jobs.db"
    monkeypatch.setenv("NEXUS_JOB_DB", str(worker_db))
    monkeypatch.setenv("NEXUS_JOB_DISPATCH", "local")
    from apps.worker.workflows import job_worker

    built = job_worker.build_worker_queue(lease_seconds=42.0)
    try:
        assert built.default_dispatcher == "worker"
        assert built.lease_seconds == 42.0
        assert built.worker_id.startswith("worker_proc_")
        assert "software_factory" in built._handlers
        assert built.worker_id in {
            w.worker_id for w in built.worker_registry.list_workers()
        }
    finally:
        built.store.close()
        built.worker_registry.close()

    store.close()
    env_store.close()


@pytest.mark.asyncio
async def test_background_queue_recovers_crashed_worker_leases(tmp_path: Path) -> None:
    db_path = tmp_path / "jobs.db"
    store = SQLiteJobStore(db_path)
    queue = BackgroundJobQueue(
        store=store,
        worker_id="worker-rec",
        default_dispatcher="worker",
        lease_seconds=30.0,
    )

    retry_job = await queue.enqueue(
        job_type="echo", payload={"n": 1}, max_retries=1
    )
    fail_job = await queue.enqueue(job_type="echo", payload={"n": 2}, max_retries=0)
    cancelled_job = await queue.enqueue(job_type="echo", payload={"n": 3})
    await queue.cancel(cancelled_job.job_id)

    now = datetime.now(UTC)
    for job, attempts in ((retry_job, 1), (fail_job, 1)):
        store.update(
            job.model_copy(
                update={
                    "status": "running",
                    "claimed_by": "dead-worker",
                    "attempts": attempts,
                    "lease_expires_at": now - timedelta(seconds=5),
                    "started_at": now - timedelta(seconds=10),
                    "progress": 0.3,
                    "progress_message": "interrupted",
                    "updated_at": now - timedelta(seconds=10),
                }
            )
        )
    assert {j.job_id for j in queue.list_recoverable()} == {
        retry_job.job_id,
        fail_job.job_id,
    }

    recovered = queue.recover_stale_jobs()
    by_id = {j.job_id: j for j in recovered}
    assert set(by_id) == {retry_job.job_id, fail_job.job_id}
    assert by_id[retry_job.job_id].status == "queued"
    assert by_id[retry_job.job_id].claimed_by is None
    assert by_id[retry_job.job_id].lease_expires_at is None
    assert by_id[retry_job.job_id].progress == 0.0
    assert by_id[fail_job.job_id].status == "failed"
    assert by_id[fail_job.job_id].completed_at is not None
    assert store.get(cancelled_job.job_id).status == "cancelled"
    assert {j.job_id for j in queue.list_recoverable()} == {retry_job.job_id}

    fresh_store = SQLiteJobStore(db_path)
    assert fresh_store.get(retry_job.job_id).status == "queued"
    assert fresh_store.get(fail_job.job_id).status == "failed"

    observed_worker_status: list[tuple[str | None, str]] = []

    async def handler(job: BackgroundJob) -> dict[str, Any]:
        worker = queue.worker_registry.get("worker-rec")
        assert worker is not None
        observed_worker_status.append((worker.current_job_id, worker.status))
        await queue.update_progress(job.job_id, 0.5, message="working")
        return {"echo": job.payload["n"]}

    queue.register_handler("echo", handler)
    done = await queue.run_next()
    assert done is not None
    assert done.job_id == retry_job.job_id
    assert done.status == "completed"
    assert done.result == {"echo": 1}
    assert done.attempts == 2
    assert done.progress == 1.0
    assert observed_worker_status == [(retry_job.job_id, "busy")]
    assert queue.worker_registry.get("worker-rec").status == "online"
    assert queue.worker_registry.get("worker-rec").current_job_id is None
    assert await queue.run_next() is None

    # Missing handler claims the job and records an explicit failure.
    orphan = await queue.enqueue(job_type="unregistered", payload={})
    failed = await queue.run_next()
    assert failed is not None and failed.job_id == orphan.job_id
    assert failed.status == "failed"
    assert failed.error == "No handler registered for job_type 'unregistered'."
    assert failed.lease_expires_at is None

    store.close()
    fresh_store.close()
