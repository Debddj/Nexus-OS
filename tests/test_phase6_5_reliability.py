"""Phase 6.5 Stage 8 — System-level reliability scenarios.

Exercises the durable execution, evaluation, resource lease, knowledge,
messaging, background job, worker registry, and worktree layers together across
concurrent projects and fresh store instances representing process restarts.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from apps.worker.workflows.artifacts import FactoryTask
from apps.worker.workflows.background_jobs import BackgroundJobQueue
from apps.worker.workflows.job_store import (
    BackgroundJob,
    SQLiteJobStore,
    SQLiteWorkerRegistry,
)
from apps.worker.workflows.knowledge_store import SQLiteProjectKnowledgeStore
from apps.worker.workflows.parallel_execution import (
    WorktreeStatus,
    WorktreeWorkspaceManager,
)
from apps.worker.workflows.project_knowledge import ProjectKnowledgeIndex
from packages.contracts.agent_messages import (
    AgentMessage,
    AgentMessageBus,
    AgentMessageStatus,
    AgentMessageType,
    SQLiteMessageStore,
)
from packages.evaluations.evaluation_store import SQLiteEvaluationStore
from packages.execution_runtime import (
    ExecutionContext,
    ExecutionRequest,
    ExecutionTarget,
    ResourceManager,
    UnifiedExecutionManager,
)
from packages.execution_runtime.execution_store import (
    DurableExecutionRecord,
    SQLiteExecutionStore,
)
from packages.execution_runtime.lease_store import SQLiteResourceLeaseStore


def _make_manager(
    tmp_path: Path,
    *,
    rm_kwargs: dict[str, Any] | None = None,
    exec_name: str = "executions.db",
    eval_name: str = "evaluations.db",
) -> UnifiedExecutionManager:
    resource_manager = ResourceManager(
        max_cpu_load_pct=101.0, **(rm_kwargs or {})
    )
    return UnifiedExecutionManager(
        resource_manager=resource_manager,
        execution_store=SQLiteExecutionStore(tmp_path / exec_name),
        evaluation_store=SQLiteEvaluationStore(tmp_path / eval_name),
    )


def _request(
    *,
    operation: str,
    expected_result: str = "Task completed successfully.",
    agent_id: str = "backend_engineer",
    project_id: str | None = "PRJ-1",
    task_id: str | None = "TASK-1",
    trace_id: str = "corr-system",
    target: ExecutionTarget = ExecutionTarget.AGENT,
    timeout_seconds: float = 5.0,
    **overrides: Any,
) -> ExecutionRequest:
    payload: dict[str, Any] = {
        "target": target,
        "operation": operation,
        "expected_result": expected_result,
        "context": ExecutionContext(
            agent_id=agent_id,
            project_id=project_id,
            task_id=task_id,
            trace_id=trace_id,
            permission_level="workspace_write",
        ),
        "timeout_seconds": timeout_seconds,
    }
    payload.update(overrides)
    return ExecutionRequest(**payload)


def _task(task_id: str, title: str, agent: str = "backend_engineer") -> FactoryTask:
    return FactoryTask(
        task_id=task_id,
        title=title,
        description="Phase 6.5 Stage 8 reliability scenario",
        assigned_agent=agent,
    )


@pytest.mark.asyncio
async def test_multi_agent_workflow_evaluations_messages_and_cancel_survive_restart(
    tmp_path: Path,
) -> None:
    manager = _make_manager(tmp_path)
    cancellation_started = asyncio.Event()

    async def agent_handler(request: ExecutionRequest) -> dict[str, Any]:
        role = request.context.agent_id
        if request.operation == "cancel_me":
            cancellation_started.set()
            await asyncio.sleep(30.0)
            return {"should": "never complete"}
        if "architect" in role:
            return {
                "system_architecture": ["api", "worker", "storage"],
                "api_specifications": [{"method": "POST", "path": "/tasks"}],
                "security_design": ["least privilege", "audit log"],
                "adrs": ["ADR-001 durable runtime"],
            }
        if "backend" in role:
            return {"summary": "implemented durable task endpoint"}
        if "qa" in role:
            return {"executed": True, "all_passed": False, "total_failed": 2}
        if "debugger" in role:
            return {"retest_passed": True, "regressions_introduced": False}
        raise AssertionError(f"Unexpected role {role}")

    manager.register_handler(ExecutionTarget.AGENT, agent_handler)
    correlation = "corr-multi-agent-system"
    project_id = "PRJ-WORKFLOW"

    architecture = await manager.execute(
        _request(
            operation="design_architecture",
            expected_result="Complete architecture with all required sections.",
            agent_id="architect",
            project_id=project_id,
            task_id="TASK-ARCH",
            trace_id=correlation,
        )
    )
    backend = await manager.execute(
        _request(
            operation="implement_feature",
            agent_id="backend_engineer",
            project_id=project_id,
            task_id="TASK-BACKEND",
            trace_id=correlation,
        )
    )
    qa = await manager.execute(
        _request(
            operation="run_tests",
            agent_id="qa_engineer",
            project_id=project_id,
            task_id="TASK-QA",
            trace_id=correlation,
        )
    )
    debugger = await manager.execute(
        _request(
            operation="fix_regression",
            agent_id="debugger",
            project_id=project_id,
            task_id="TASK-DEBUG",
            trace_id=correlation,
        )
    )

    assert architecture.status == "completed"
    assert architecture.evaluation_status == "passed"
    assert architecture.quality_score == 1.0
    assert backend.evaluation_status == "passed"
    assert qa.status == "completed"
    assert qa.evaluation_status == "failed"
    assert qa.recovery_required is True
    assert qa.recovery_recommendation == "assign_debugger"
    assert qa.quality_score == 0.2
    assert debugger.status == "completed"
    assert debugger.evaluation_status == "passed"
    assert debugger.recovery_required is False

    for request in (architecture, backend, qa, debugger):
        events = manager.event_handler.history(request_id=request.request_id)
        assert [event.event_type for event in events] == [
            "execution.started",
            "execution.completed",
        ]
        assert all(
            event.payload["correlation_id"] == correlation for event in events
        )

    # Inter-agent handoffs are durable, idempotent, and tied to the same
    # workflow correlation as the execution/evaluation records.
    message_store = SQLiteMessageStore(tmp_path / "messages.db")
    bus = AgentMessageBus(store=message_store, max_retries=2)
    assignment_backend = bus.send(
        AgentMessage(
            message_id="MSG-BACKEND",
            correlation_id=correlation,
            sender="architect",
            recipient="backend_engineer",
            message_type=AgentMessageType.TASK_ASSIGNMENT,
            project_id=project_id,
            task_id="TASK-BACKEND",
            payload={"objective": "implement durable endpoint"},
        )
    )
    duplicate = bus.send(
        AgentMessage(
            message_id="MSG-BACKEND",
            correlation_id="tampered",
            sender="architect",
            recipient="qa_engineer",
            message_type=AgentMessageType.STATUS_UPDATE,
            payload={"objective": "tampered"},
        )
    )
    assert duplicate == assignment_backend
    assert duplicate.payload == {"objective": "implement durable endpoint"}

    bus.send(
        AgentMessage(
            message_id="MSG-QA",
            correlation_id=correlation,
            sender="architect",
            recipient="qa_engineer",
            message_type=AgentMessageType.TASK_ASSIGNMENT,
            project_id=project_id,
            task_id="TASK-QA",
            payload={"objective": "run regression tests"},
        )
    )
    bus.send(
        AgentMessage(
            message_id="MSG-ESCALATION",
            correlation_id=correlation,
            sender="qa_engineer",
            recipient="debugger",
            message_type=AgentMessageType.ESCALATION,
            project_id=project_id,
            task_id="TASK-QA",
            payload={
                "recommendation": qa.recovery_recommendation,
                "quality_score": qa.quality_score,
            },
        )
    )
    backend_consumed = bus.consume(
        "backend_engineer",
        consumer_id="worker-backend",
        message_id="MSG-BACKEND",
    )
    assert backend_consumed is not None
    assert backend_consumed.status == AgentMessageStatus.PROCESSED
    assert (
        bus.consume(
            "backend_engineer",
            consumer_id="worker-backend",
            message_id="MSG-BACKEND",
        )
        is None
    )
    assert (
        bus.consume(
            "qa_engineer",
            consumer_id="worker-qa",
            message_id="MSG-QA",
        )
        is not None
    )
    escalation_consumed = bus.consume(
        "debugger",
        consumer_id="worker-debugger",
        message_id="MSG-ESCALATION",
    )
    assert escalation_consumed is not None
    assert escalation_consumed.payload["recommendation"] == "assign_debugger"

    # Cancellation propagates through the durable execution lifecycle and is
    # evaluated/persisted separately from the execution status.
    cancel_request = _request(
        operation="cancel_me",
        agent_id="qa_engineer",
        project_id=project_id,
        task_id="TASK-CANCEL",
        trace_id=correlation,
    )
    cancel_task = asyncio.create_task(manager.execute(cancel_request))
    await asyncio.wait_for(cancellation_started.wait(), timeout=2.0)
    running = manager.get_execution_by_request(cancel_request.request_id)
    assert running is not None and running.status == "running"
    manager.request_cancel(running.execution_id, reason="operator stopped workflow")
    cancelled = await asyncio.wait_for(cancel_task, timeout=2.0)
    assert cancelled.status == "cancelled"
    assert cancelled.error == "operator stopped workflow"
    assert cancelled.evaluation_status == "failed"
    assert cancelled.recovery_required is True
    cancelled_record = manager.get_execution(running.execution_id)
    assert cancelled_record is not None
    assert cancelled_record.status == "cancelled"
    assert cancelled_record.evaluation_status == "failed"
    assert cancelled_record.cancel_requested is True
    assert cancelled_record.completed_at is not None
    cancel_events = manager.event_handler.history(
        request_id=cancel_request.request_id
    )
    assert [event.event_type for event in cancel_events] == [
        "execution.started",
        "execution.cancelled",
    ]
    assert all(
        event.payload["correlation_id"] == correlation for event in cancel_events
    )

    execution_ids = {
        architecture.metadata["execution_id"],
        backend.metadata["execution_id"],
        qa.metadata["execution_id"],
        debugger.metadata["execution_id"],
        cancelled.metadata["execution_id"],
    }
    assert len(execution_ids) == 5
    manager.close()
    message_store.close()

    # Restart: fresh instances read every layer from disk.
    fresh_manager = _make_manager(tmp_path)
    records = fresh_manager.list_executions(correlation_id=correlation)
    assert {record.execution_id for record in records} == execution_ids
    assert all(record.status == "completed" for record in records if record.execution_id != cancelled.metadata["execution_id"])
    persisted_cancel = fresh_manager.get_execution(cancelled.metadata["execution_id"])
    assert persisted_cancel is not None
    assert persisted_cancel.status == "cancelled"
    assert persisted_cancel.cancel_reason == "operator stopped workflow"
    assert persisted_cancel.recovery_required is True

    evaluations = fresh_manager.list_evaluations(correlation_id=correlation)
    assert len(evaluations) == 5
    failed_eval = next(e for e in evaluations if e.role == "qa_engineer" and e.execution_id == qa.metadata["execution_id"])
    assert failed_eval.passed is False
    assert failed_eval.recovery_recommendation == "assign_debugger"
    passed_roles = {e.role for e in evaluations if e.passed}
    assert {"architect", "backend_engineer", "debugger"} <= passed_roles
    cancel_eval = next(
        e for e in evaluations if e.execution_id == cancelled.metadata["execution_id"]
    )
    assert cancel_eval.passed is False
    assert cancel_eval.recovery_recommendation == "diagnose_and_retry"

    fresh_messages = SQLiteMessageStore(tmp_path / "messages.db")
    fresh_bus = AgentMessageBus(store=fresh_messages, max_retries=2)
    history = fresh_bus.history(correlation_id=correlation)
    assert {m.message_id for m in history} == {
        "MSG-BACKEND",
        "MSG-QA",
        "MSG-ESCALATION",
    }
    assert all(m.status == AgentMessageStatus.PROCESSED for m in history)
    assert (
        fresh_bus.consume(
            "debugger",
            consumer_id="worker-debugger",
            message_id="MSG-ESCALATION",
        )
        is None
    )
    receipts = fresh_messages.list_receipts()
    assert {(r["message_id"], r["consumer_id"]) for r in receipts} == {
        ("MSG-BACKEND", "worker-backend"),
        ("MSG-QA", "worker-qa"),
        ("MSG-ESCALATION", "worker-debugger"),
    }
    fresh_messages.close()
    fresh_manager.close()


@pytest.mark.asyncio
async def test_concurrent_projects_enforce_atomic_limits_rate_limits_and_sandbox_failure(
    tmp_path: Path,
) -> None:
    lease_db = tmp_path / "leases.db"
    lease_stores = [
        SQLiteResourceLeaseStore(lease_db),
        SQLiteResourceLeaseStore(lease_db),
        SQLiteResourceLeaseStore(lease_db),
    ]
    limit_kwargs: dict[str, Any] = {
        "max_concurrent_model_requests": 4,
        "max_active_sandboxes": 1,
        "max_concurrent_per_provider": 1,
        "max_concurrent_per_project": 1,
        "max_concurrent_per_agent": 1,
        "queue_timeout_seconds": 0.05,
        "lease_seconds": 60.0,
    }
    managers = [
        UnifiedExecutionManager(
            resource_manager=ResourceManager(
                max_cpu_load_pct=101.0,
                lease_store=lease_stores[index],
                **limit_kwargs,
            ),
            execution_store=SQLiteExecutionStore(
                tmp_path / f"exec_{index}.db"
            ),
            evaluation_store=SQLiteEvaluationStore(
                tmp_path / f"eval_{index}.db"
            ),
        )
        for index in range(3)
    ]

    started_count = 0
    two_started = asyncio.Event()
    four_started = asyncio.Event()
    release = asyncio.Event()

    async def agent_handler(request: ExecutionRequest) -> dict[str, Any]:
        nonlocal started_count
        started_count += 1
        if started_count >= 2:
            two_started.set()
        if started_count >= 4:
            four_started.set()
        await release.wait()
        return {"summary": f"{request.context.agent_id} completed"}

    for manager in managers:
        manager.register_handler(ExecutionTarget.AGENT, agent_handler)

    async def blocked_request(
        manager: UnifiedExecutionManager,
        *,
        project_id: str,
        provider: str,
        agent_id: str,
        trace_id: str,
    ) -> Any:
        return await manager.execute(
            _request(
                operation="requires_capacity",
                expected_result="Request completed",
                agent_id=agent_id,
                project_id=project_id,
                task_id=f"TASK-{trace_id}",
                trace_id=trace_id,
                preferred_provider=provider,
                queue_timeout_seconds=0.04,
                timeout_seconds=2.0,
            )
        )

    # Two projects run concurrently through independent managers sharing only
    # the durable lease store.
    task_a = asyncio.create_task(
        managers[0].execute(
            _request(
                operation="project_a_work",
                agent_id="backend_engineer",
                project_id="PRJ-A",
                task_id="TASK-A",
                trace_id="corr-a",
                preferred_provider="gemini",
            )
        )
    )
    task_b = asyncio.create_task(
        managers[1].execute(
            _request(
                operation="project_b_work",
                agent_id="frontend_engineer",
                project_id="PRJ-B",
                task_id="TASK-B",
                trace_id="corr-b",
                preferred_provider="openai",
            )
        )
    )
    tasks: list[asyncio.Task[Any]] = [task_a, task_b]
    outcomes: list[Any] = []
    try:
        await asyncio.wait_for(two_started.wait(), timeout=3.0)
        live_snapshot = lease_stores[2].snapshot()
        assert live_snapshot.active_model_requests == 2
        assert live_snapshot.active_by_project == {"PRJ-A": 1, "PRJ-B": 1}
        assert live_snapshot.active_by_provider == {"gemini": 1, "openai": 1}
        assert live_snapshot.active_by_agent == {
            "backend_engineer": 1,
            "frontend_engineer": 1,
        }

        # Each hierarchical limit is enforced independently (total capacity is
        # not exhausted yet).
        project_blocked = await blocked_request(
            managers[1],
            project_id="PRJ-A",
            provider="anthropic",
            agent_id="qa_engineer",
            trace_id="corr-block-project",
        )
        provider_blocked = await blocked_request(
            managers[1],
            project_id="PRJ-C",
            provider="gemini",
            agent_id="qa_engineer",
            trace_id="corr-block-provider",
        )
        agent_blocked = await blocked_request(
            managers[1],
            project_id="PRJ-D",
            provider="anthropic",
            agent_id="backend_engineer",
            trace_id="corr-block-agent",
        )
        for blocked in (project_blocked, provider_blocked, agent_blocked):
            assert blocked.status == "throttled"
            assert blocked.evaluation_status == "not_evaluated"
            assert blocked.error is not None and "Timed out" in blocked.error
            persisted = managers[1].get_execution(
                blocked.metadata["execution_id"]
            )
            assert persisted is not None
            assert persisted.status == "throttled"
            assert persisted.evaluation_status == "not_evaluated"

        # Fill total model capacity with two more distinct projects.
        task_c = asyncio.create_task(
            managers[1].execute(
                _request(
                    operation="project_c_work",
                    agent_id="qa_engineer",
                    project_id="PRJ-C",
                    task_id="TASK-C",
                    trace_id="corr-c",
                    preferred_provider="anthropic",
                )
            )
        )
        task_d = asyncio.create_task(
            managers[1].execute(
                _request(
                    operation="project_d_work",
                    agent_id="debugger",
                    project_id="PRJ-D",
                    task_id="TASK-D",
                    trace_id="corr-d",
                    preferred_provider="mistral",
                )
            )
        )
        tasks.extend([task_c, task_d])
        await asyncio.wait_for(four_started.wait(), timeout=3.0)
        assert lease_stores[2].snapshot().active_model_requests == 4

        total_blocked = await blocked_request(
            managers[2],
            project_id="PRJ-E",
            provider="meta",
            agent_id="security_engineer",
            trace_id="corr-block-total",
        )
        assert total_blocked.status == "throttled"
        assert total_blocked.evaluation_status == "not_evaluated"
        assert total_blocked.error is not None and "Timed out" in total_blocked.error
        total_record = managers[2].get_execution(
            total_blocked.metadata["execution_id"]
        )
        assert total_record is not None and total_record.status == "throttled"
    finally:
        release.set()
        outcomes = await asyncio.wait_for(asyncio.gather(*tasks), timeout=5.0)

    assert all(result.status == "completed" for result in outcomes)
    assert all(result.evaluation_status == "passed" for result in outcomes)
    for store in lease_stores:
        drained = store.snapshot()
        assert drained.active_model_requests == 0
        assert drained.active_by_project == {}
        assert drained.active_by_provider == {}
        assert drained.active_by_agent == {}

    # Provider rate limits persist in the shared lease coordinator and block a
    # fresh manager before any slot is acquired.
    managers[0].resource_manager.mark_rate_limited(
        "anthropic", cooldown_seconds=60.0
    )
    fresh_admission = managers[2].resource_manager.check_admission(
        target="agent", provider="anthropic"
    )
    assert fresh_admission.allowed is False
    assert "rate-limited" in fresh_admission.reason
    assert "anthropic" in managers[2].resource_manager.snapshot().rate_limited_providers
    rate_limited = await managers[2].execute(
        _request(
            operation="rate_limited_call",
            agent_id="qa_engineer",
            project_id="PRJ-RATE",
            task_id="TASK-RATE",
            trace_id="corr-rate-limited",
            preferred_provider="anthropic",
            queue_timeout_seconds=0.04,
        )
    )
    assert rate_limited.status == "throttled"
    assert rate_limited.evaluation_status == "not_evaluated"
    assert rate_limited.error is not None and "rate-limited" in rate_limited.error
    assert managers[2].get_execution(rate_limited.metadata["execution_id"]).status == "throttled"

    # A failing sandbox releases its durable lease and records an authoritative
    # evaluation failure; a subsequent sandbox run recovers cleanly.
    async def failing_sandbox(_request: ExecutionRequest) -> dict[str, Any]:
        raise RuntimeError("sandbox runtime crashed")

    managers[2].register_handler(ExecutionTarget.SANDBOX, failing_sandbox)
    sandbox_failure = await managers[2].execute(
        _request(
            target=ExecutionTarget.SANDBOX,
            operation="run_sandbox_tests",
            expected_result="Sandbox command completed.",
            agent_id="qa_engineer",
            project_id="PRJ-SANDBOX",
            task_id="TASK-SANDBOX",
            trace_id="corr-sandbox-fail",
        )
    )
    assert sandbox_failure.status == "failed"
    assert sandbox_failure.evaluation_status == "failed"
    assert sandbox_failure.quality_score == 0.0
    assert sandbox_failure.recovery_required is True
    assert sandbox_failure.recovery_recommendation == "diagnose_and_retry"
    assert "sandbox runtime crashed" in str(
        managers[2].get_execution(sandbox_failure.metadata["execution_id"]).error
    )
    assert lease_stores[2].snapshot().active_sandboxes == 0

    async def healthy_sandbox(_request: ExecutionRequest) -> dict[str, Any]:
        return {"sandbox_tests": "all passed"}

    managers[2].register_handler(ExecutionTarget.SANDBOX, healthy_sandbox)
    sandbox_recovered = await managers[2].execute(
        _request(
            target=ExecutionTarget.SANDBOX,
            operation="run_sandbox_tests",
            expected_result="Sandbox command completed.",
            agent_id="qa_engineer",
            project_id="PRJ-SANDBOX",
            task_id="TASK-SANDBOX-2",
            trace_id="corr-sandbox-ok",
        )
    )
    assert sandbox_recovered.status == "completed"
    assert sandbox_recovered.evaluation_status == "passed"
    assert lease_stores[2].snapshot().active_sandboxes == 0

    for manager in managers:
        manager.close()
    for store in lease_stores:
        store.close()


@pytest.mark.asyncio
async def test_crashed_worker_leases_recover_with_cancellation_and_streamed_progress(
    tmp_path: Path,
) -> None:
    jobs_db = tmp_path / "jobs.db"
    store = SQLiteJobStore(jobs_db)
    crashed_queue = BackgroundJobQueue(
        store=store,
        worker_id="worker-crashed",
        default_dispatcher="worker",
        lease_seconds=30.0,
    )
    retry_job = await crashed_queue.enqueue(
        job_type="echo", payload={"n": 1}, max_retries=1
    )
    fatal_job = await crashed_queue.enqueue(
        job_type="echo", payload={"n": 2}, max_retries=0
    )
    cancelled_job = await crashed_queue.enqueue(
        job_type="echo", payload={"n": 3}, max_retries=1
    )
    assert retry_job.status == "queued"
    assert fatal_job.status == "queued"

    now = datetime.now(UTC)
    expired_at = now - timedelta(seconds=5)
    for job in (retry_job, fatal_job):
        claimed = crashed_queue.store.claim(
            job.job_id, "worker-crashed", lease_seconds=30.0
        )
        assert claimed is not None
        assert claimed.status == "running"
        assert claimed.attempts == 1
        crashed_queue.store.update(
            claimed.model_copy(
                update={
                    "lease_expires_at": expired_at,
                    "updated_at": now - timedelta(seconds=10),
                }
            )
        )
    crashed_queue.worker_registry.close()
    store.close()

    # A fresh worker registry marks the dead worker stale while the new worker
    # registers online.
    registry = SQLiteWorkerRegistry(jobs_db)
    stale_workers = registry.mark_stale(
        stale_after_seconds=60.0, now=now + timedelta(seconds=120)
    )
    assert [worker.worker_id for worker in stale_workers] == ["worker-crashed"]
    assert stale_workers[0].status == "stale"

    events: list[tuple[str, str, str, float]] = []

    async def on_event(kind: str, job: BackgroundJob) -> None:
        events.append((kind, job.job_id, job.status, job.progress))

    recovered_store = SQLiteJobStore(jobs_db)
    queue = BackgroundJobQueue(
        store=recovered_store,
        worker_registry=registry,
        worker_id="worker-recovered",
        default_dispatcher="worker",
        lease_seconds=30.0,
        event_callback=on_event,
    )
    recovered = queue.recover_stale_jobs()
    recovered_by_id = {job.job_id: job for job in recovered}
    assert set(recovered_by_id) == {retry_job.job_id, fatal_job.job_id}
    assert recovered_by_id[retry_job.job_id].status == "queued"
    assert recovered_by_id[retry_job.job_id].claimed_by is None
    assert recovered_by_id[retry_job.job_id].lease_expires_at is None
    assert recovered_by_id[fatal_job.job_id].status == "failed"
    assert (
        recovered_by_id[fatal_job.job_id].error
        == "Worker lease expired; job marked failed."
    )

    cancelled = await queue.cancel(cancelled_job.job_id)
    assert cancelled is not None
    assert cancelled.status == "cancelled"
    assert cancelled.cancel_requested is True
    assert [job.job_id for job in queue.list_recoverable()] == [retry_job.job_id]
    assert recovered_store.claim(cancelled_job.job_id, "other-worker", 30.0) is None

    handler_started = asyncio.Event()
    allow_finish = asyncio.Event()

    async def echo_handler(job: BackgroundJob) -> dict[str, Any]:
        handler_started.set()
        await queue.update_progress(
            job.job_id, 0.4, message="halfway after recovery"
        )
        await allow_finish.wait()
        return {"echo": job.payload["n"]}

    queue.register_handler("echo", echo_handler)
    run_task = asyncio.create_task(queue.run_job(retry_job.job_id))

    stream_task: asyncio.Task[None] | None = None
    streamed: list[tuple[str, float, str | None]] = []
    try:
        await asyncio.wait_for(handler_started.wait(), timeout=2.0)
        saw_progress = asyncio.Event()

        async def collect_stream() -> None:
            async for snapshot in queue.stream(
                retry_job.job_id, timeout=5.0, poll_interval=0.01
            ):
                streamed.append(
                    (snapshot.status, snapshot.progress, snapshot.progress_message)
                )
                if snapshot.progress == 0.4:
                    saw_progress.set()

        stream_task = asyncio.create_task(collect_stream())
        await asyncio.wait_for(saw_progress.wait(), timeout=2.0)
        allow_finish.set()
        completed = await asyncio.wait_for(run_task, timeout=3.0)
        await asyncio.wait_for(stream_task, timeout=3.0)
    finally:
        allow_finish.set()
        if not run_task.done():
            run_task.cancel()
            await asyncio.gather(run_task, return_exceptions=True)
        if stream_task is not None and not stream_task.done():
            stream_task.cancel()
            await asyncio.gather(stream_task, return_exceptions=True)

    assert completed is not None
    assert completed.job_id == retry_job.job_id
    assert completed.status == "completed"
    assert completed.result == {"echo": 1}
    assert completed.attempts == 2
    assert completed.progress == 1.0
    assert completed.progress_message == "completed"
    assert completed.lease_expires_at is None
    assert ("running", 0.4, "halfway after recovery") in streamed
    assert streamed[-1] == ("completed", 1.0, "completed")

    kinds = [event[0] for event in events]
    assert "job.cancelled" in kinds
    assert ("job.cancelled", cancelled_job.job_id, "cancelled", 0.0) in events
    assert ("job.progress", retry_job.job_id, "running", 0.4) in events
    assert ("job.completed", retry_job.job_id, "completed", 1.0) in events

    fresh_registry = SQLiteWorkerRegistry(jobs_db)
    assert fresh_registry.get("worker-crashed").status == "stale"
    recovered_worker = fresh_registry.get("worker-recovered")
    assert recovered_worker is not None
    assert recovered_worker.status == "online"
    assert recovered_worker.current_job_id is None

    fresh_store = SQLiteJobStore(jobs_db)
    persisted_retry = fresh_store.get(retry_job.job_id)
    assert persisted_retry.status == "completed"
    assert persisted_retry.result == {"echo": 1}
    persisted_fatal = fresh_store.get(fatal_job.job_id)
    assert persisted_fatal.status == "failed"
    persisted_cancelled = fresh_store.get(cancelled_job.job_id)
    assert persisted_cancelled.status == "cancelled"
    assert persisted_cancelled.cancel_requested is True

    fresh_store.close()
    fresh_registry.close()
    registry.close()
    recovered_store.close()


@pytest.mark.asyncio
async def test_full_stack_restart_recovery_across_durable_stores_and_worktrees(
    tmp_path: Path,
) -> None:
    # --- Seed durable state before simulating a process restart -----------------
    knowledge_ws = tmp_path / "knowledge_project"
    knowledge_ws.mkdir()
    (knowledge_ws / "README.md").write_text(
        "# Architecture\n\nService layers and durability notes.\n", encoding="utf-8"
    )
    (knowledge_ws / "service.py").write_text(
        "def run():\n    return 1\n", encoding="utf-8"
    )
    knowledge_db = tmp_path / "knowledge.db"
    knowledge_store = SQLiteProjectKnowledgeStore(knowledge_db)
    initial_snapshot = ProjectKnowledgeIndex(store=knowledge_store).build(
        "PRJ-RESTART", knowledge_ws
    )
    assert knowledge_store.get_index_version("PRJ-RESTART") == 1
    (knowledge_ws / "service.py").write_text(
        "def run():\n    return 1\n\ndef retry():\n    return run()\n",
        encoding="utf-8",
    )
    updated_snapshot = ProjectKnowledgeIndex(store=knowledge_store).build(
        "PRJ-RESTART", knowledge_ws
    )
    assert updated_snapshot.changed_files == ["service.py"]
    assert updated_snapshot.fingerprint != initial_snapshot.fingerprint
    assert knowledge_store.get_index_version("PRJ-RESTART") == 2
    knowledge_store.close()

    messages_db = tmp_path / "messages.db"
    message_store = SQLiteMessageStore(messages_db)
    bus = AgentMessageBus(store=message_store, max_retries=1)
    bus.send(
        AgentMessage(
            message_id="MSG-PENDING",
            correlation_id="corr-restart",
            sender="architect",
            recipient="debugger",
            message_type=AgentMessageType.STATUS_UPDATE,
            project_id="PRJ-R",
            payload={"note": "still queued"},
        )
    )
    bus.send(
        AgentMessage(
            message_id="MSG-DLQ",
            correlation_id="corr-restart",
            sender="architect",
            recipient="debugger",
            message_type=AgentMessageType.ESCALATION,
            project_id="PRJ-R",
            payload={"note": "needs replay"},
        )
    )
    exhausted = bus.nack("MSG-DLQ", error="processing failed")
    assert exhausted.status == AgentMessageStatus.FAILED
    moved = bus.move_failed_to_dead_letter(
        recipient="debugger", project_id="PRJ-R", reason="manual review"
    )
    assert [message.message_id for message in moved] == ["MSG-DLQ"]
    message_store.close()

    manager = _make_manager(tmp_path)

    async def completed_handler(_request: ExecutionRequest) -> dict[str, Any]:
        return {"summary": "completed before restart"}

    manager.register_handler(ExecutionTarget.AGENT, completed_handler)
    normal_req = _request(
        operation="pre_restart_work",
        agent_id="backend_engineer",
        project_id="PRJ-R",
        task_id="TASK-NORMAL",
        trace_id="corr-normal",
    )
    normal_result = await manager.execute(normal_req)
    assert normal_result.status == "completed"
    assert normal_result.evaluation_status == "passed"
    normal_execution_id = normal_result.metadata["execution_id"]
    now = datetime.now(UTC)
    stale_record = DurableExecutionRecord(
        request_id="req-stale-restart",
        correlation_id="corr-stale-restart",
        target="agent",
        operation="abandoned_work",
        project_id="PRJ-R",
        status="running",
        worker_id="dead-worker",
        created_at=now - timedelta(seconds=600),
        updated_at=now - timedelta(seconds=300),
    )
    manager.execution_store.save(stale_record)
    manager.close()

    jobs_db = tmp_path / "jobs.db"
    job_store = SQLiteJobStore(jobs_db)
    old_queue = BackgroundJobQueue(
        store=job_store,
        worker_id="worker-old",
        default_dispatcher="worker",
        lease_seconds=30.0,
    )
    retry_job = await old_queue.enqueue(
        job_type="echo", payload={"n": 11}, max_retries=1
    )
    fatal_job = await old_queue.enqueue(
        job_type="echo", payload={"n": 12}, max_retries=0
    )
    for job in (retry_job, fatal_job):
        claimed = old_queue.store.claim(job.job_id, "worker-old", lease_seconds=30.0)
        assert claimed is not None
        old_queue.store.update(
            claimed.model_copy(
                update={
                    "lease_expires_at": now - timedelta(seconds=5),
                    "updated_at": now - timedelta(seconds=10),
                }
            )
        )
    old_queue.worker_registry.close()
    job_store.close()

    factory_project = tmp_path / "factory_project"
    worktree_manager = WorktreeWorkspaceManager(factory_project)
    worktree_manager.init_repo()

    async def worktree_executor(task: FactoryTask, wt_path: Path) -> None:
        if task.task_id == "FAIL":
            (wt_path / "debug.txt").write_text("retain me", encoding="utf-8")
            raise RuntimeError("retained failure after restart")
        (wt_path / "merged.txt").write_text("merged work", encoding="utf-8")

    wave_results = await worktree_manager.execute_wave_concurrently(
        [
            _task("OK", "Merged task"),
            _task("FAIL", "Failed task", "qa_engineer"),
        ],
        worktree_executor,
        max_concurrency=2,
        run_id="run-restart",
    )
    assert wave_results["OK"][1] is None
    assert "retained failure after restart" in str(wave_results["FAIL"][1])
    ok_record = worktree_manager.get_worktree_record("OK", run_id="run-restart")
    fail_record = worktree_manager.get_worktree_record("FAIL", run_id="run-restart")
    assert ok_record.status == WorktreeStatus.MERGED
    assert ok_record.cleaned is True
    assert not Path(ok_record.path).exists()
    assert fail_record.status == WorktreeStatus.FAILED
    assert fail_record.cleaned is False
    assert Path(fail_record.path).exists()

    active_path, active_branch = worktree_manager.create_task_worktree(
        _task("ACTIVE", "Abandoned active task"), run_id="run-active"
    )
    cancelled_path, cancelled_branch = worktree_manager.create_task_worktree(
        _task("CANCELLED", "Cancelled task"), run_id="run-cancelled"
    )
    worktree_manager.mark_run_cancelled("run-cancelled")
    assert active_path.exists() and cancelled_path.exists()

    # --- Restart: recover every layer through fresh instances -------------------
    fresh_manager = _make_manager(tmp_path)
    stale_recovered = fresh_manager.recover_stale_executions(
        stale_after_seconds=60.0
    )
    assert [record.execution_id for record in stale_recovered] == [
        stale_record.execution_id
    ]
    recovered_stale = fresh_manager.get_execution(stale_record.execution_id)
    assert recovered_stale is not None
    assert recovered_stale.status == "failed"
    assert recovered_stale.evaluation_status == "failed"
    assert recovered_stale.recovery_required is True
    recovered_normal = fresh_manager.get_execution(normal_execution_id)
    assert recovered_normal is not None
    assert recovered_normal.status == "completed"
    assert recovered_normal.evaluation_status == "passed"
    normal_evaluations = fresh_manager.list_evaluations(
        correlation_id="corr-normal"
    )
    assert len(normal_evaluations) == 1
    assert normal_evaluations[0].passed is True
    assert fresh_manager.list_evaluations(
        execution_id=normal_execution_id, passed=True
    )

    fresh_knowledge = SQLiteProjectKnowledgeStore(knowledge_db)
    assert fresh_knowledge.get_index_version("PRJ-RESTART") == 2
    assert [
        version["index_version"]
        for version in fresh_knowledge.list_index_versions("PRJ-RESTART")
    ] == [1, 2]
    reloaded_snapshot = fresh_knowledge.load("PRJ-RESTART")
    assert reloaded_snapshot is not None
    assert reloaded_snapshot.fingerprint == updated_snapshot.fingerprint
    assert reloaded_snapshot.changed_files == ["service.py"]
    assert "retry" in reloaded_snapshot.symbol_index["service.py"]
    hits = fresh_knowledge.search_embeddings("PRJ-RESTART", "retry", top_k=2)
    assert hits and hits[0]["path"] == "service.py"
    fresh_index = ProjectKnowledgeIndex(store=fresh_knowledge)
    retained_context = fresh_index.retrieve_for_task(
        "PRJ-RESTART", "retry service", top_k=2
    )
    assert retained_context["project_id"] == "PRJ-RESTART"
    assert retained_context["relevant_files"]
    noop_snapshot = fresh_index.build("PRJ-RESTART", knowledge_ws)
    assert noop_snapshot.fingerprint == updated_snapshot.fingerprint
    assert noop_snapshot.changed_files == []
    assert fresh_knowledge.get_index_version("PRJ-RESTART") == 2

    fresh_messages = SQLiteMessageStore(messages_db)
    fresh_bus = AgentMessageBus(store=fresh_messages, max_retries=1)
    dead_letters = fresh_bus.dead_letters(
        recipient="debugger", project_id="PRJ-R"
    )
    assert [message.message_id for message in dead_letters] == ["MSG-DLQ"]
    assert [
        message.message_id for message in fresh_bus.inbox("debugger")
    ] == ["MSG-PENDING"]
    replayed = fresh_bus.replay_dead_letter("MSG-DLQ")
    assert replayed.status == AgentMessageStatus.PENDING
    assert replayed.retry_count == 0
    assert replayed.last_error is None
    assert (
        fresh_bus.consume(
            "debugger", consumer_id="worker-restart", message_id="MSG-DLQ"
        )
        is not None
    )
    assert (
        fresh_bus.consume(
            "debugger",
            consumer_id="worker-restart",
            message_id="MSG-PENDING",
        )
        is not None
    )
    fresh_messages.close()

    fresh_registry = SQLiteWorkerRegistry(jobs_db)
    stale_workers = fresh_registry.mark_stale(
        stale_after_seconds=60.0, now=now + timedelta(seconds=120)
    )
    assert [worker.worker_id for worker in stale_workers] == ["worker-old"]
    assert stale_workers[0].status == "stale"
    fresh_job_store = SQLiteJobStore(jobs_db)
    fresh_queue = BackgroundJobQueue(
        store=fresh_job_store,
        worker_registry=fresh_registry,
        worker_id="worker-restart",
        default_dispatcher="worker",
        lease_seconds=30.0,
    )
    recovered_jobs = {
        job.job_id: job for job in fresh_queue.recover_stale_jobs()
    }
    assert set(recovered_jobs) == {retry_job.job_id, fatal_job.job_id}
    assert recovered_jobs[retry_job.job_id].status == "queued"
    assert recovered_jobs[fatal_job.job_id].status == "failed"

    async def echo_handler(job: BackgroundJob) -> dict[str, Any]:
        return {"echo": job.payload["n"]}

    fresh_queue.register_handler("echo", echo_handler)
    completed_job = await fresh_queue.run_next()
    assert completed_job is not None
    assert completed_job.job_id == retry_job.job_id
    assert completed_job.status == "completed"
    assert completed_job.result == {"echo": 11}
    assert completed_job.attempts == 2
    assert fresh_queue.list_recoverable() == []
    verified_jobs = SQLiteJobStore(jobs_db)
    assert verified_jobs.get(fatal_job.job_id).status == "failed"
    assert verified_jobs.get(retry_job.job_id).status == "completed"
    assert fresh_registry.get("worker-old").status == "stale"
    assert fresh_registry.get("worker-restart").status == "online"

    fresh_worktrees = WorktreeWorkspaceManager(factory_project)
    persisted_worktrees = {
        record.task_id: record
        for record in fresh_worktrees.list_worktree_records()
    }
    assert persisted_worktrees["FAIL"].status == WorktreeStatus.FAILED
    assert persisted_worktrees["FAIL"].cleaned is False
    assert Path(persisted_worktrees["FAIL"].path).exists()
    assert persisted_worktrees["OK"].cleaned is True
    assert persisted_worktrees["ACTIVE"].status == WorktreeStatus.ACTIVE
    assert persisted_worktrees["CANCELLED"].status == WorktreeStatus.CANCELLED

    discovered = fresh_worktrees.discover_abandoned_worktrees(
        max_age_seconds=0.0
    )
    assert {record.task_id for record in discovered} == {
        "ACTIVE",
        "CANCELLED",
    }
    assert all(
        record.status == WorktreeStatus.ABANDONED for record in discovered
    )
    preview = fresh_worktrees.cleanup_abandoned_worktrees(
        max_age_seconds=0.0, dry_run=True
    )
    assert set(preview) == {"ACTIVE", "CANCELLED"}
    assert active_path.exists() and cancelled_path.exists()
    cleaned = fresh_worktrees.cleanup_abandoned_worktrees(
        max_age_seconds=0.0
    )
    assert set(cleaned) == {"ACTIVE", "CANCELLED"}
    assert not active_path.exists() and not cancelled_path.exists()
    assert not (factory_project / ".git" / "refs" / "heads" / active_branch).exists()
    assert (
        not (factory_project / ".git" / "refs" / "heads" / cancelled_branch).exists()
    )
    fresh_worktrees.finalize_run("run-restart")
    final_failed = fresh_worktrees.get_worktree_record("FAIL", run_id="run-restart")
    assert final_failed.status == WorktreeStatus.FAILED
    assert final_failed.cleaned is False
    assert Path(final_failed.path).exists()
    assert fresh_worktrees.cleanup_all_worktrees() == []
    assert Path(final_failed.path).exists()

    verified_jobs.close()
    fresh_job_store.close()
    fresh_registry.close()
    fresh_knowledge.close()
    fresh_manager.close()
