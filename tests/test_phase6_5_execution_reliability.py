"""Phase 6.5 Stages 1-3 — Durable execution, resource leases, and evaluations.

Covers:
- Stage 1: durable execution records, correlation, cancellation propagation,
  and stale execution recovery across store instances/managers.
- Stage 2: atomic resource acquisition, per-provider/project/agent limits,
  durable cross-manager leases, rate limits, provider health, lease expiry.
- Stage 3: authoritative evaluation outcomes persisted separately from
  execution status and routed into the LangGraph/Supervisor decision loop.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from apps.worker.agents.supervisor import SupervisorAgent
from apps.worker.graphs.state import IntentCategory, NexusState
from apps.worker.orchestration.factory_bridge import UnifiedFactoryExecutionHandler
from packages.evaluations.dev_loop import evaluate_execution
from packages.evaluations.evaluation_store import (
    InMemoryEvaluationStore,
    SQLiteEvaluationStore,
    StoredEvaluation,
)
from packages.execution_runtime import (
    ExecutionContext,
    ExecutionRequest,
    ExecutionTarget,
    ResourceManager,
    ResourceUnavailableError,
    UnifiedExecutionManager,
)
from packages.execution_runtime.execution_store import (
    DurableExecutionRecord,
    InMemoryExecutionStore,
    SQLiteExecutionStore,
)
from packages.execution_runtime.lease_store import (
    InMemoryResourceLeaseStore,
    SQLiteResourceLeaseStore,
)


def _make_manager(
    tmp_path: Path,
    *,
    rm_kwargs: dict[str, Any] | None = None,
    manager_kwargs: dict[str, Any] | None = None,
) -> UnifiedExecutionManager:
    rm = ResourceManager(max_cpu_load_pct=101.0, **(rm_kwargs or {}))
    return UnifiedExecutionManager(
        resource_manager=rm,
        execution_store=SQLiteExecutionStore(tmp_path / "executions.db"),
        evaluation_store=SQLiteEvaluationStore(tmp_path / "evaluations.db"),
        **(manager_kwargs or {}),
    )


def _request(
    *,
    operation: str = "implement_feature",
    expected_result: str = "Feature implemented",
    agent_id: str = "backend_engineer",
    project_id: str | None = "PRJ-1",
    task_id: str | None = "TASK-1",
    trace_id: str = "corr-phase6-5",
    timeout_seconds: float = 5.0,
    **overrides: Any,
) -> ExecutionRequest:
    payload = {
        "target": ExecutionTarget.AGENT,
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


# --------------------------------------------------------------------- Stage 1


def test_execution_store_persists_lifecycle_fields_across_instances(tmp_path: Path) -> None:
    db_path = tmp_path / "executions.db"
    store = SQLiteExecutionStore(db_path)
    now = datetime.now(UTC)
    record = DurableExecutionRecord(
        request_id="req-1",
        correlation_id="corr-1",
        target="agent",
        operation="build_endpoint",
        agent_id="backend_engineer",
        project_id="PRJ-1",
        task_id="TASK-1",
        status="running",
        worker_id="worker-1",
        metadata={"owner_id": "user-1"},
        created_at=now,
        updated_at=now,
    )
    store.save(record)

    fresh = SQLiteExecutionStore(db_path)
    loaded = fresh.get(record.execution_id)
    assert loaded is not None
    assert loaded.request_id == "req-1"
    assert loaded.correlation_id == "corr-1"
    assert loaded.target == "agent"
    assert loaded.operation == "build_endpoint"
    assert loaded.agent_id == "backend_engineer"
    assert loaded.project_id == "PRJ-1"
    assert loaded.task_id == "TASK-1"
    assert loaded.status == "running"
    assert loaded.worker_id == "worker-1"
    assert loaded.metadata == {"owner_id": "user-1"}
    assert loaded.created_at.tzinfo is not None

    assert fresh.get_by_request_id("req-1") == loaded
    assert [r.execution_id for r in fresh.list_records(status="running", correlation_id="corr-1")] == [
        record.execution_id
    ]
    assert fresh.list_records(project_id="PRJ-1")
    assert fresh.list_records(status="failed") == []

    second = DurableExecutionRecord(
        request_id="req-2", correlation_id="corr-2", target="tool", operation="read_repo"
    )
    fresh.save(second)
    limited = fresh.list_records(limit=1)
    assert len(limited) == 1

    cancelled = store.request_cancel(record.execution_id, reason="operator stop")
    assert cancelled is not None
    assert cancelled.cancel_requested is True
    assert cancelled.cancel_reason == "operator stop"
    assert fresh.get(record.execution_id).cancel_requested is True
    assert store.request_cancel("missing") is None

    store.close()
    fresh.close()


@pytest.mark.asyncio
async def test_execution_lifecycle_persists_evaluation_and_correlation(
    tmp_path: Path,
) -> None:
    mgr = _make_manager(tmp_path)

    async def _handler(_req: ExecutionRequest) -> dict[str, Any]:
        return {"summary": "built"}

    mgr.register_handler(ExecutionTarget.AGENT, _handler)
    req = _request(
        operation="implement_feature",
        expected_result="Feature implemented",
        trace_id="corr-life",
    )
    res = await mgr.execute(req)

    assert res.status == "completed"
    assert res.evaluation_status == "passed"
    assert res.quality_score == 1.0
    assert res.recovery_required is False
    assert res.correlation_id == "corr-life"
    execution_id = res.metadata["execution_id"]

    fresh_exec = SQLiteExecutionStore(tmp_path / "executions.db")
    record = fresh_exec.get(execution_id)
    assert record is not None
    assert record.request_id == req.request_id
    assert record.status == "completed"
    assert record.evaluation_status == "passed"
    assert record.quality_score == 1.0
    assert record.recovery_required is False
    assert record.correlation_id == "corr-life"
    assert record.project_id == "PRJ-1"
    assert record.task_id == "TASK-1"
    assert record.started_at is not None and record.completed_at is not None
    assert fresh_exec.get_by_request_id(req.request_id).execution_id == execution_id

    fresh_eval = SQLiteEvaluationStore(tmp_path / "evaluations.db")
    evaluations = fresh_eval.list_evaluations(execution_id=execution_id)
    assert len(evaluations) == 1
    ev = evaluations[0]
    assert ev.execution_id == execution_id
    assert ev.role == "backend_engineer"
    assert ev.input_request == "implement_feature"
    assert ev.expected_result == "Feature implemented"
    assert ev.actual_result == {"summary": "built"}
    assert ev.passed is True
    assert ev.quality_score == 1.0
    assert ev.correlation_id == "corr-life"
    assert ev.owner_id is None

    assert [r.execution_id for r in mgr.list_executions(correlation_id="corr-life")] == [
        execution_id
    ]
    assert mgr.list_executions(project_id="PRJ-1")
    assert mgr.list_evaluations(execution_id=execution_id, passed=True)

    events = mgr.event_handler.history(request_id=req.request_id)
    event_types = [evt.event_type for evt in events]
    assert "execution.started" in event_types
    assert "execution.completed" in event_types
    assert all(evt.payload.get("correlation_id") == "corr-life" for evt in events)

    fresh_exec.close()
    fresh_eval.close()
    mgr.close()


@pytest.mark.asyncio
async def test_execution_status_is_separate_from_authoritative_evaluation(
    tmp_path: Path,
) -> None:
    mgr = _make_manager(tmp_path)

    async def _incomplete_architect(_req: ExecutionRequest) -> dict[str, Any]:
        return {"system_architecture": "layers"}

    mgr.register_handler(ExecutionTarget.AGENT, _incomplete_architect)
    req = _request(
        operation="design_architecture",
        expected_result="Complete architecture sections",
        agent_id="architect",
        trace_id="corr-arch",
    )
    res = await mgr.execute(req)

    assert res.status == "completed"
    assert res.evaluation_status == "failed"
    assert res.quality_score is not None and res.quality_score < 0.7
    assert res.recovery_required is True
    assert res.recovery_recommendation == "re_run_architect_with_missing_prd_sections"
    execution_id = res.metadata["execution_id"]

    fresh_exec = SQLiteExecutionStore(tmp_path / "executions.db")
    record = fresh_exec.get(execution_id)
    assert record.status == "completed"
    assert record.evaluation_status == "failed"
    assert record.recovery_required is True

    fresh_eval = SQLiteEvaluationStore(tmp_path / "evaluations.db")
    evaluations = fresh_eval.list_evaluations(execution_id=execution_id)
    assert len(evaluations) == 1
    stored = evaluations[0]
    assert stored.passed is False
    assert stored.actual_result == {"system_architecture": "layers"}
    assert stored.recovery_recommendation == "re_run_architect_with_missing_prd_sections"
    assert any("api_specifications" in d for d in stored.identified_deficiencies)
    assert mgr.list_evaluations(execution_id=execution_id, passed=True) == []

    async def _boom(_req: ExecutionRequest) -> dict[str, Any]:
        raise RuntimeError("handler exploded")

    mgr.register_handler(ExecutionTarget.AGENT, _boom)
    failed = await mgr.execute(
        _request(operation="explode", agent_id="backend_engineer", trace_id="corr-boom")
    )
    assert failed.status == "failed"
    assert failed.evaluation_status == "failed"
    assert failed.quality_score == 0.0
    assert failed.recovery_required is True
    failed_id = failed.metadata["execution_id"]
    failed_evals = mgr.list_evaluations(execution_id=failed_id)
    assert failed_evals[0].passed is False
    assert failed_evals[0].recovery_recommendation == "diagnose_and_retry"
    assert any("handler exploded" in d for d in failed_evals[0].identified_deficiencies)

    async def _slow(_req: ExecutionRequest) -> dict[str, Any]:
        await asyncio.sleep(1.0)
        return {"ok": True}

    mgr.register_handler(ExecutionTarget.AGENT, _slow)
    timed_out = await mgr.execute(
        _request(operation="slow", timeout_seconds=0.02, trace_id="corr-slow")
    )
    assert timed_out.status == "timed_out"
    assert timed_out.evaluation_status == "failed"
    assert timed_out.recovery_required is True
    timed_out_record = mgr.get_execution(timed_out.metadata["execution_id"])
    assert timed_out_record.status == "timed_out"
    assert timed_out_record.evaluation_status == "failed"
    assert mgr.list_evaluations(execution_id=timed_out_record.execution_id)

    fresh_exec.close()
    fresh_eval.close()
    mgr.close()


@pytest.mark.asyncio
async def test_cancel_propagates_to_active_execution(tmp_path: Path) -> None:
    mgr = _make_manager(tmp_path)
    started = asyncio.Event()

    async def _blocking(_req: ExecutionRequest) -> dict[str, Any]:
        started.set()
        await asyncio.sleep(30)
        return {"ok": True}

    mgr.register_handler(ExecutionTarget.AGENT, _blocking)
    req = _request(operation="long_build", trace_id="corr-cancel")
    task = asyncio.create_task(mgr.execute(req))
    await asyncio.wait_for(started.wait(), timeout=2.0)

    record = mgr.get_execution_by_request(req.request_id)
    assert record is not None and record.status == "running"
    updated = mgr.request_cancel(record.execution_id, reason="operator cancelled")
    assert updated is not None and updated.cancel_requested is True

    res = await asyncio.wait_for(task, timeout=2.0)
    assert res.status == "cancelled"
    assert res.error == "operator cancelled"
    assert res.evaluation_status == "failed"
    assert res.recovery_required is True
    assert res.correlation_id == "corr-cancel"

    persisted = mgr.get_execution(record.execution_id)
    assert persisted.status == "cancelled"
    assert persisted.cancel_requested is True
    assert persisted.cancel_reason == "operator cancelled"
    assert persisted.completed_at is not None

    evals = mgr.list_evaluations(execution_id=record.execution_id)
    assert len(evals) == 1
    assert evals[0].passed is False
    assert evals[0].actual_result == {"error": "operator cancelled"}
    assert evals[0].correlation_id == "corr-cancel"

    events = mgr.event_handler.history(request_id=req.request_id)
    cancelled_events = [e for e in events if e.event_type == "execution.cancelled"]
    assert len(cancelled_events) == 1
    assert cancelled_events[0].payload["correlation_id"] == "corr-cancel"

    assert mgr.cancel_execution("exec_missing") is None
    mgr.close()


@pytest.mark.asyncio
async def test_cancel_queued_execution_skips_handler_and_evaluation(tmp_path: Path) -> None:
    mgr = _make_manager(
        tmp_path,
        rm_kwargs={"max_concurrent_model_requests": 1, "queue_timeout_seconds": 10.0},
    )
    called = False

    async def _handler(_req: ExecutionRequest) -> dict[str, Any]:
        nonlocal called
        called = True
        return {"ok": True}

    mgr.register_handler(ExecutionTarget.AGENT, _handler)
    req = _request(operation="queued_work", trace_id="corr-queued-cancel")
    async with mgr.resource_manager.model_slot():
        task = asyncio.create_task(mgr.execute(req))
        record = None
        for _ in range(100):
            record = mgr.get_execution_by_request(req.request_id)
            if record is not None:
                break
            await asyncio.sleep(0.01)
        assert record is not None and record.status == "pending"
        mgr.request_cancel(record.execution_id, reason="cancelled while queued")
        res = await asyncio.wait_for(task, timeout=2.0)

    assert called is False
    assert res.status == "cancelled"
    assert res.error == "cancelled while queued"
    assert res.evaluation_status == "not_evaluated"
    persisted = mgr.get_execution(record.execution_id)
    assert persisted.status == "cancelled"
    assert mgr.list_evaluations(execution_id=record.execution_id) == []
    assert mgr.resource_manager.snapshot().active_model_requests == 0
    mgr.close()


def test_stale_execution_recovery_marks_failed_and_requires_recovery(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "executions.db"
    store = SQLiteExecutionStore(db_path)
    now = datetime.now(UTC)
    stale = DurableExecutionRecord(
        request_id="req-stale",
        correlation_id="corr-stale",
        target="agent",
        operation="abandoned",
        status="running",
        created_at=now - timedelta(seconds=400),
        updated_at=now - timedelta(seconds=300),
    )
    fresh = DurableExecutionRecord(
        request_id="req-fresh",
        target="agent",
        operation="active",
        status="running",
        created_at=now,
        updated_at=now,
    )
    completed = DurableExecutionRecord(
        request_id="req-done",
        target="agent",
        operation="done",
        status="completed",
        created_at=now - timedelta(seconds=500),
        updated_at=now - timedelta(seconds=400),
    )
    for item in (stale, fresh, completed):
        store.save(item)

    recovered = store.recover_stale(stale_after_seconds=60.0, now=now)
    assert [r.execution_id for r in recovered] == [stale.execution_id]
    assert recovered[0].status == "failed"
    assert recovered[0].evaluation_status == "failed"
    assert recovered[0].recovery_required is True
    assert "restarted" in (recovered[0].error or "")
    assert recovered[0].completed_at == now

    fresh_store = SQLiteExecutionStore(db_path)
    assert fresh_store.get(stale.execution_id).status == "failed"
    assert fresh_store.get(fresh.execution_id).status == "running"
    assert fresh_store.get(completed.execution_id).status == "completed"

    # A unified manager over a new store instance recovers remaining stale work.
    mgr = UnifiedExecutionManager(
        resource_manager=ResourceManager(max_cpu_load_pct=101.0),
        execution_store=fresh_store,
        evaluation_store=InMemoryEvaluationStore(),
    )
    later = now + timedelta(seconds=120)
    manager_recovered = mgr.recover_stale_executions(stale_after_seconds=60.0, now=later)
    assert [r.execution_id for r in manager_recovered] == [fresh.execution_id]
    assert fresh_store.get(fresh.execution_id).status == "failed"
    assert mgr.get_execution(fresh.execution_id).recovery_required is True
    assert mgr.get_execution(completed.execution_id).status == "completed"

    store.close()
    fresh_store.close()


def test_in_memory_execution_store_implements_same_contract() -> None:
    store = InMemoryExecutionStore()
    now = datetime.now(UTC)
    record = DurableExecutionRecord(
        request_id="req-mem",
        correlation_id="corr-mem",
        target="tool",
        operation="run",
        status="pending",
        created_at=now - timedelta(seconds=120),
        updated_at=now - timedelta(seconds=120),
    )
    store.save(record)
    assert store.get(record.execution_id) == record
    assert store.get_by_request_id("req-mem") == record
    store.request_cancel(record.execution_id, reason="stop")
    assert store.get(record.execution_id).cancel_requested is True
    recovered = store.recover_stale(
        stale_after_seconds=30.0, now=now + timedelta(seconds=120)
    )
    assert [r.execution_id for r in recovered] == [record.execution_id]
    assert recovered[0].recovery_required is True


# --------------------------------------------------------------------- Stage 2


@pytest.mark.asyncio
async def test_durable_resource_leases_are_shared_across_managers(tmp_path: Path) -> None:
    db_path = tmp_path / "leases.db"
    store1 = SQLiteResourceLeaseStore(db_path)
    store2 = SQLiteResourceLeaseStore(db_path)
    limits = {
        "max_cpu_load_pct": 101.0,
        "max_concurrent_model_requests": 1,
        "max_active_sandboxes": 1,
        "max_concurrent_per_provider": 1,
        "max_concurrent_per_project": 1,
        "max_concurrent_per_agent": 1,
        "queue_timeout_seconds": 1.0,
        "lease_seconds": 60.0,
    }
    rm1 = ResourceManager(lease_store=store1, **limits)
    rm2 = ResourceManager(lease_store=store2, **limits)

    async with rm1.model_slot(
        provider="gemini", project_id="PRJ-A", agent_id="backend_engineer"
    ) as lease:
        assert lease.lease_id
        assert lease.released is False
        snap1 = rm1.snapshot()
        snap2 = rm2.snapshot()
        for snap in (snap1, snap2):
            assert snap.active_model_requests == 1
            assert snap.active_by_provider == {"gemini": 1}
            assert snap.active_by_project == {"PRJ-A": 1}
            assert snap.active_by_agent == {"backend_engineer": 1}

        with pytest.raises(ResourceUnavailableError, match="Timed out"):
            async with rm2.model_slot(
                provider="openai", project_id="PRJ-B", timeout=0.03
            ):
                raise AssertionError("total model limit must be enforced atomically")

        with pytest.raises(ResourceUnavailableError, match="Timed out"):
            async with rm2.model_slot(
                provider="gemini", project_id="PRJ-B", timeout=0.03
            ):
                raise AssertionError("per-provider limit must be enforced")

        with pytest.raises(ResourceUnavailableError, match="Timed out"):
            async with rm2.model_slot(
                provider="openai", project_id="PRJ-A", timeout=0.03
            ):
                raise AssertionError("per-project limit must be enforced")

    after = store2.snapshot()
    assert after.active_model_requests == 0
    assert after.active_by_provider == {}
    assert after.active_by_project == {}
    assert after.active_by_agent == {}

    async with rm2.model_slot(provider="gemini", project_id="PRJ-A") as second:
        assert second.lease_id
        assert store1.snapshot().active_model_requests == 1

    async with rm1.sandbox_slot(project_id="PRJ-A", agent_id="qa_engineer"):
        with pytest.raises(ResourceUnavailableError, match="Timed out"):
            async with rm2.sandbox_slot(project_id="PRJ-B", timeout=0.03):
                raise AssertionError("shared sandbox limit must be enforced")

    # Durable provider rate limits are visible to every manager/process.
    rm1.mark_rate_limited("gemini", cooldown_seconds=60.0)
    limits2 = store2.get_rate_limits()
    assert "gemini" in limits2 and limits2["gemini"] > datetime.now(UTC)
    assert "gemini" in rm1.snapshot().rate_limited_providers
    assert "gemini" in rm2.snapshot().rate_limited_providers
    admission = rm2.check_admission(target="agent", provider="gemini")
    assert admission.allowed is False
    assert "rate-limited" in admission.reason

    rm2.set_provider_status("openai", "offline")
    offline = rm2.check_admission(target="agent", provider="openai")
    assert offline.allowed is False
    assert "offline" in offline.reason
    assert rm2.check_admission(target="agent", provider="anthropic").allowed is True

    store1.close()
    store2.close()


@pytest.mark.asyncio
async def test_sqlite_lease_store_atomic_expiry_and_in_memory_parity(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "leases.db"
    store = SQLiteResourceLeaseStore(db_path)
    now = datetime.now(UTC)
    record = store.acquire(
        resource="model",
        holder="pid:1",
        provider="openai",
        project_id="PRJ-1",
        agent_id="debugger",
        max_total=1,
        max_provider=1,
        max_project=1,
        max_agent=1,
        lease_seconds=0.05,
        now=now,
    )
    assert record is not None and record.status == "active"

    fresh = SQLiteResourceLeaseStore(db_path)
    blocked = fresh.acquire(
        resource="model",
        max_total=1,
        max_provider=1,
        lease_seconds=30.0,
        now=now,
    )
    assert blocked is None

    snap = fresh.snapshot(now=now)
    assert snap.active_model_requests == 1
    assert snap.active_by_provider == {"openai": 1}
    assert snap.active_by_project == {"PRJ-1": 1}
    assert snap.active_by_agent == {"debugger": 1}

    assert store.renew(record.lease_id, 60.0) is True
    assert store.renew("missing-lease", 60.0) is False
    assert fresh.recover_expired(now=now + timedelta(seconds=1)) == []
    expired = fresh.recover_expired(now=datetime.now(UTC) + timedelta(seconds=120))
    assert [r.lease_id for r in expired] == [record.lease_id]
    assert expired[0].status == "expired"
    assert store.release(record.lease_id) is False
    assert store.snapshot().active_model_requests == 0
    assert store.get_rate_limits() == {}

    memory = InMemoryResourceLeaseStore()
    mem_record = memory.acquire(
        resource="sandbox",
        project_id="PRJ-1",
        max_total=1,
        max_project=1,
        lease_seconds=60.0,
    )
    assert mem_record is not None
    assert memory.acquire(resource="sandbox", max_total=1, now=now + timedelta(seconds=1)) is None
    assert memory.snapshot(now=now + timedelta(seconds=1)).active_sandboxes == 1
    assert memory.recover_expired(now=now + timedelta(seconds=61))
    assert memory.snapshot(now=now + timedelta(seconds=61)).active_sandboxes == 0
    memory.set_rate_limit("gemini", now + timedelta(seconds=30))
    assert "gemini" in memory.snapshot(now=now).rate_limited_providers
    assert memory.get_rate_limits(now=now + timedelta(seconds=31)) == {}

    store.close()
    fresh.close()


@pytest.mark.asyncio
async def test_unified_manager_enforces_per_agent_and_provider_with_durable_leases(
    tmp_path: Path,
) -> None:
    store = SQLiteResourceLeaseStore(tmp_path / "leases.db")
    mgr = UnifiedExecutionManager(
        resource_manager=ResourceManager(
            max_cpu_load_pct=101.0,
            max_concurrent_model_requests=4,
            max_concurrent_per_agent=1,
            max_concurrent_per_provider=1,
            queue_timeout_seconds=0.05,
            lease_store=store,
            lease_seconds=60.0,
        ),
        execution_store=SQLiteExecutionStore(tmp_path / "executions.db"),
        evaluation_store=SQLiteEvaluationStore(tmp_path / "evaluations.db"),
    )

    async def _handler(_req: ExecutionRequest) -> dict[str, Any]:
        await asyncio.sleep(0.01)
        return {"ok": True}

    mgr.register_handler(ExecutionTarget.AGENT, _handler)
    ok = await mgr.execute(
        _request(agent_id="backend_engineer", trace_id="corr-ok")
    )
    assert ok.status == "completed" and ok.evaluation_status == "passed"

    # Hold the only provider slot in one manager; another manager times out.
    async with mgr.resource_manager.model_slot(provider="gemini", project_id="OTHER"):
        blocked = await mgr.execute(
            _request(
                agent_id="qa_engineer",
                preferred_provider="gemini",
                queue_timeout_seconds=0.02,
                expected_result="QA passed",
            )
        )
    assert blocked.status == "throttled"
    assert blocked.evaluation_status == "not_evaluated"
    assert blocked.error is not None and "Timed out" in blocked.error
    throttled_record = mgr.get_execution(blocked.metadata["execution_id"])
    assert throttled_record.status == "throttled"
    assert throttled_record.evaluation_status == "not_evaluated"

    mgr.close()
    store.close()


# --------------------------------------------------------------------- Stage 3


def test_evaluation_store_persists_filters_deletes(tmp_path: Path) -> None:
    db_path = tmp_path / "evaluations.db"
    store = SQLiteEvaluationStore(db_path)
    failed = evaluate_execution(
        role="architect",
        input_request="design_architecture",
        expected_result="Complete architecture sections",
        actual_result={"system_architecture": "layers"},
    )
    passed = evaluate_execution(
        role="backend_engineer",
        input_request="implement_feature",
        expected_result="Feature implemented",
        actual_result={"summary": "built"},
    )
    first = StoredEvaluation(
        **failed.model_dump(),
        execution_id="exec-1",
        owner_id="user-1",
        correlation_id="corr-1",
    )
    second = StoredEvaluation(
        **passed.model_dump(),
        execution_id="exec-2",
        owner_id="user-2",
        correlation_id="corr-2",
    )
    store.save(first)
    store.save(second)

    fresh = SQLiteEvaluationStore(db_path)
    loaded = fresh.get(first.evaluation_id)
    assert loaded is not None
    assert loaded.execution_id == "exec-1"
    assert loaded.owner_id == "user-1"
    assert loaded.correlation_id == "corr-1"
    assert loaded.passed is False
    assert loaded.recovery_recommendation == "re_run_architect_with_missing_prd_sections"
    assert loaded.actual_result == {"system_architecture": "layers"}

    assert len(fresh.list_evaluations()) == 2
    assert [e.evaluation_id for e in fresh.list_evaluations(passed=False)] == [
        first.evaluation_id
    ]
    assert [e.evaluation_id for e in fresh.list_evaluations(role="backend_engineer")] == [
        second.evaluation_id
    ]
    assert [e.evaluation_id for e in fresh.list_evaluations(execution_id="exec-2")] == [
        second.evaluation_id
    ]
    assert [e.evaluation_id for e in fresh.list_evaluations(correlation_id="corr-1")] == [
        first.evaluation_id
    ]
    assert len(fresh.list_evaluations(limit=1)) == 1

    # Re-saving an evaluation updates the persisted outcome.
    revised = first.model_copy(update={"passed": True, "quality_score": 1.0})
    fresh.save(revised)
    assert fresh.get(first.evaluation_id).passed is True
    fresh.delete(first.evaluation_id)
    assert fresh.get(first.evaluation_id) is None
    assert len(fresh.list_evaluations()) == 1

    memory = InMemoryEvaluationStore()
    memory.save(first)
    assert memory.get(first.evaluation_id) == first
    assert len(memory.list_evaluations(passed=False)) == 1
    memory.delete(first.evaluation_id)
    assert memory.get(first.evaluation_id) is None

    store.close()
    fresh.close()


@pytest.mark.asyncio
async def test_factory_evaluation_failure_persists_and_routes_recovery(
    tmp_path: Path,
) -> None:
    mgr = _make_manager(tmp_path)

    class _StubFactoryRunner:
        async def run(
            self,
            *,
            project_name: str,
            request: str,
            workspace_path: Path,
            **kwargs: Any,
        ) -> Any:
            return SimpleNamespace(
                run_id="run-stub-1",
                status="failed",
                escalation_reason="task T1 failed",
                tasks=[
                    SimpleNamespace(
                        task_id="T1",
                        title="Implement API",
                        assigned_agent="backend_engineer",
                        status="failed",
                        error="simulated task failure",
                    )
                ],
                delivery=SimpleNamespace(documents=[]),
            )

    bridge = UnifiedFactoryExecutionHandler(
        workspaces_root=tmp_path / "ws",
        execution_manager=mgr,
        factory_runner=_StubFactoryRunner(),
    )
    state = NexusState(
        intent=IntentCategory.SOFTWARE_DEVELOPMENT.value,
        user_request="Build a reliable service",
        current_agent="software_factory",
        project_id="PRJ-FACTORY",
        metadata={"project_name": "Factory Reliability"},
    )
    outcome = await bridge.handle(state)

    assert outcome["completed_tasks"] == []
    assert len(outcome["failed_tasks"]) == 1
    assert outcome["failed_tasks"][0]["error"] == "simulated task failure"
    assert outcome["evaluation_status"] == "failed"
    assert outcome["recovery_required"] is True
    assert outcome["recovery_recommendation"] == "inspect_failed_tasks_and_recover"
    assert outcome["quality_score"] == 0.25
    assert outcome["correlation_id"] == state.request_id
    assert outcome["factory_run_id"] == "run-stub-1"
    assert "failed via unified runtime" in outcome["summary"]

    execution_id = outcome["execution_id"]
    record = mgr.get_execution(execution_id)
    assert record is not None
    assert record.status == "completed"  # handler executed
    assert record.evaluation_status == "failed"  # objective not achieved
    assert record.recovery_required is True
    assert record.project_id == "PRJ-FACTORY"

    evals = mgr.list_evaluations(execution_id=execution_id)
    assert len(evals) == 1
    assert evals[0].role == "software_factory"
    assert evals[0].passed is False
    assert evals[0].recovery_recommendation == "inspect_failed_tasks_and_recover"
    assert evals[0].actual_result["status"] == "failed"
    assert evals[0].correlation_id == state.request_id

    # Evaluation failure is visible to the LangGraph/Supervisor decision loop.
    merged = state.model_copy(
        update={k: v for k, v in outcome.items() if k in NexusState.model_fields}
    )
    verdict = SupervisorAgent().evaluate(merged)
    assert verdict.satisfied is False
    assert verdict.recommended_strategy.value != "none" if hasattr(
        verdict.recommended_strategy, "value"
    ) else str(verdict.recommended_strategy) != "none"

    mgr.close()
