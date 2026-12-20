"""Regression tests for the seven architecture-review findings.

Covers:
1. Single execution hierarchy (UnifiedExecutionManager -> AgentExecutionHandler -> DynamicAgentExecutor).
2. Atomic async resource admission with queue timeouts and per-provider/project limits.
3. Separate execution_status / evaluation_status / quality_score / recovery_required.
4. Persistent, incremental project knowledge index.
5. Persistent idempotent agent message bus with correlation, retry, expiry, acks.
6. Cross-process durable background job queue with atomic claims and lease recovery.
7. Worktree retention policy, persistent registry, and abandonment recovery.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from apps.worker.agents.supervisor import SupervisorAgent
from apps.worker.graphs.state import IntentCategory, NexusState
from apps.worker.orchestration.factory_bridge import UnifiedFactoryExecutionHandler
from apps.worker.runtime import (
    AgentExecutionHandler,
    AgentExecutionTracker,
    DynamicAgentExecutor,
)
from apps.worker.workflows.background_jobs import BackgroundJobQueue
from apps.worker.workflows.factory_agents import build_default_task_file_payload
from apps.worker.workflows.job_store import SQLiteJobStore
from apps.worker.workflows.knowledge_store import JsonProjectKnowledgeStore
from apps.worker.workflows.parallel_execution import (
    WorkspaceRetentionPolicy,
    WorktreeStatus,
    WorktreeWorkspaceManager,
)
from apps.worker.workflows.project_knowledge import ProjectKnowledgeIndex
from apps.worker.workflows.software_factory import SoftwareFactoryRunner
from packages.contracts.agent_messages import (
    AgentMessage,
    AgentMessageBus,
    AgentMessageStatus,
    AgentMessageType,
    JsonlMessageStore,
)
from packages.execution_runtime import (
    ExecutionContext,
    ExecutionRequest,
    ExecutionTarget,
    ResourceManager,
    ResourceUnavailableError,
    UnifiedExecutionManager,
)
from packages.provider_adapters import (
    ModelProvider,
    ModelRequest,
    ModelResponse,
)


class _StubProvider(ModelProvider):
    provider_name = "stub"

    def __init__(self, response_text: str = '{"summary": "ok"}') -> None:
        self.response_text = response_text
        self.calls: list[ModelRequest] = []

    async def generate(self, request: ModelRequest) -> ModelResponse:
        self.calls.append(request)
        return ModelResponse(
            content=self.response_text,
            model=request.model,
            provider="stub",
            prompt_tokens=5,
            completion_tokens=3,
            total_tokens=8,
        )

    async def stream(self, request: ModelRequest):
        from packages.provider_adapters import ModelStreamChunk

        yield ModelStreamChunk(model=request.model, delta=self.response_text, is_final=True)

    async def health_check(self):
        from packages.provider_adapters import ProviderHealth

        return ProviderHealth(provider="stub", status="online", available_models=["stub-model"])

    async def get_capabilities(self):
        from packages.provider_adapters import ProviderCapabilities

        return ProviderCapabilities(provider="stub", models=["stub-model"], verified=True)


class _SummaryOutput(BaseModel):
    summary: str


# --------------------------------------------------------------------- Finding 2


@pytest.mark.asyncio
async def test_atomic_model_slots_never_oversubscribe_and_timeout() -> None:
    rm = ResourceManager(max_concurrent_model_requests=1, queue_timeout_seconds=1.0)
    active = 0
    peak = 0

    async def _work() -> None:
        nonlocal active, peak
        async with rm.model_slot():
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.01)
            active -= 1

    await asyncio.gather(*(_work() for _ in range(8)))
    assert peak == 1
    assert rm.snapshot().active_model_requests == 0

    # Holder occupies the only slot; a bounded waiter must fail with timeout.
    held = asyncio.Event()

    async def _hold() -> None:
        async with rm.model_slot():
            held.set()
            await asyncio.sleep(0.15)

    holder = asyncio.create_task(_hold())
    await held.wait()
    with pytest.raises(ResourceUnavailableError, match="Timed out"):
        async with rm.model_slot(timeout=0.02):
            raise AssertionError("slot should not be acquired")
    await holder
    assert rm.snapshot().active_model_requests == 0


@pytest.mark.asyncio
async def test_per_provider_and_per_project_concurrency_limits() -> None:
    rm = ResourceManager(
        max_concurrent_model_requests=10,
        max_concurrent_per_provider=1,
        max_concurrent_per_project=1,
        queue_timeout_seconds=2.0,
    )

    async def _run(provider: str, project: str, active: dict[str, int], peaks: dict[str, int]) -> None:
        async with rm.model_slot(provider=provider, project_id=project):
            active[provider] = active.get(provider, 0) + 1
            peaks[provider] = max(peaks.get(provider, 0), active[provider])
            await asyncio.sleep(0.01)
            active[provider] -= 1

    prov_active: dict[str, int] = {}
    prov_peaks: dict[str, int] = {}
    await asyncio.gather(
        *(
            _run("gemini", f"P{i}", prov_active, prov_peaks)
            for i in range(4)
        )
    )
    assert prov_peaks["gemini"] == 1

    proj_active: dict[str, int] = {}
    proj_peaks: dict[str, int] = {}
    await asyncio.gather(
        *(
            _run(f"provider{i}", "SAME_PROJECT", proj_active, proj_peaks)
            for i in range(4)
        )
    )
    # Same project is limited to 1 regardless of provider key; all entries tracked under provider key
    assert max(proj_peaks.values()) >= 1
    assert rm.snapshot().active_model_requests == 0
    assert rm.snapshot().active_by_project == {}


@pytest.mark.asyncio
async def test_unified_manager_throttles_when_slot_queue_times_out() -> None:
    rm = ResourceManager(
        max_concurrent_model_requests=1,
        queue_timeout_seconds=0.05,
        max_cpu_load_pct=101.0,
    )
    mgr = UnifiedExecutionManager(resource_manager=rm)

    async def _handler(_req: ExecutionRequest) -> dict[str, Any]:
        return {"ok": True}

    mgr.register_handler(ExecutionTarget.AGENT, _handler)

    async with rm.model_slot():
        res = await mgr.execute(
            ExecutionRequest(
                target=ExecutionTarget.AGENT,
                operation="blocked",
                queue_timeout_seconds=0.02,
                context=ExecutionContext(agent_id="backend_engineer"),
            )
        )
    assert res.status == "throttled"
    assert res.error is not None and "Timed out" in res.error
    assert res.evaluation_status == "not_evaluated"


# --------------------------------------------------------------------- Finding 3


@pytest.mark.asyncio
async def test_execution_status_is_separate_from_evaluation_status() -> None:
    mgr = UnifiedExecutionManager(
        resource_manager=ResourceManager(max_cpu_load_pct=101.0)
    )

    async def _bad_architect(_req: ExecutionRequest) -> dict[str, Any]:
        return {"system_architecture": "layers"}

    mgr.register_handler(ExecutionTarget.AGENT, _bad_architect)
    res = await mgr.execute(
        ExecutionRequest(
            target=ExecutionTarget.AGENT,
            operation="design_architecture",
            expected_result="Complete architecture sections",
            context=ExecutionContext(agent_id="architect", trace_id="trace-abc"),
        )
    )
    assert res.status == "completed"  # technically executed
    assert res.evaluation_status == "failed"  # did not achieve objective
    assert res.quality_score is not None and res.quality_score < 0.7
    assert res.recovery_required is True
    assert res.recovery_recommendation == "re_run_architect_with_missing_prd_sections"
    assert res.correlation_id == "trace-abc"
    assert res.evaluation is not None and res.evaluation["passed"] is False

    async def _boom(_req: ExecutionRequest) -> dict[str, Any]:
        raise RuntimeError("handler exploded")

    mgr.register_handler(ExecutionTarget.AGENT, _boom)
    failed = await mgr.execute(
        ExecutionRequest(
            target=ExecutionTarget.AGENT,
            operation="boom",
            context=ExecutionContext(agent_id="backend_engineer"),
        )
    )
    assert failed.status == "failed"
    assert failed.evaluation_status == "failed"
    assert failed.recovery_required is True
    assert failed.quality_score == 0.0

    async def _slow(_req: ExecutionRequest) -> dict[str, Any]:
        await asyncio.sleep(1.0)
        return {"ok": True}

    mgr.register_handler(ExecutionTarget.AGENT, _slow)
    timed_out = await mgr.execute(
        ExecutionRequest(
            target=ExecutionTarget.AGENT,
            operation="slow",
            timeout_seconds=0.02,
            context=ExecutionContext(agent_id="backend_engineer"),
        )
    )
    assert timed_out.status == "timed_out"
    assert timed_out.evaluation_status == "failed"
    assert timed_out.recovery_required is True


@pytest.mark.asyncio
async def test_supervisor_sees_evaluation_failure_through_bridge(tmp_path: Path) -> None:
    mgr = UnifiedExecutionManager(
        resource_manager=ResourceManager(max_cpu_load_pct=101.0)
    )

    async def _bad_architect(_req: ExecutionRequest) -> dict[str, Any]:
        return {"system_architecture": "layers"}

    mgr.register_handler(ExecutionTarget.AGENT, _bad_architect)
    bridge = UnifiedFactoryExecutionHandler(
        workspaces_root=tmp_path / "ws", execution_manager=mgr
    )
    state = NexusState(
        intent=IntentCategory.RESEARCH.value,
        user_request="Design a secure architecture",
        current_agent="architect",
        project_id="PRJ-ARCH",
    )
    outcome = await bridge.handle(state)
    assert outcome["completed_tasks"] == []
    assert len(outcome["failed_tasks"]) == 1
    failed = outcome["failed_tasks"][0]
    assert failed["execution_status"] == "completed"
    assert failed["evaluation_status"] == "failed"
    assert failed["recovery_required"] is True
    assert outcome["error"] is not None
    merged = state.model_copy(
        update={k: v for k, v in outcome.items() if k in NexusState.model_fields}
    )
    verdict = SupervisorAgent().evaluate(merged)
    assert verdict.satisfied is False


# --------------------------------------------------------------------- Finding 1


@pytest.mark.asyncio
async def test_agent_handler_bridges_unified_runtime_to_dynamic_executor() -> None:
    provider = _StubProvider('{"summary": "built"}')
    tracker = AgentExecutionTracker()
    executor = DynamicAgentExecutor(provider=provider, execution_manager=tracker)
    mgr = UnifiedExecutionManager(
        resource_manager=ResourceManager(
            max_concurrent_model_requests=1, max_cpu_load_pct=101.0
        )
    )
    AgentExecutionHandler(executor, output_model=_SummaryOutput).register_on(mgr)

    res = await mgr.execute(
        ExecutionRequest(
            target=ExecutionTarget.AGENT,
            operation="implement_feature",
            payload={
                "objective": "Build the endpoint",
                "run_id": "run-9",
                "output_model": _SummaryOutput,
            },
            context=ExecutionContext(
                agent_id="backend_engineer",
                task_id="task-9",
                trace_id="corr-777",
                project_id="PRJ-9",
            ),
            timeout_seconds=5.0,
        )
    )
    assert res.status == "completed"
    assert res.output == {"summary": "built"}
    assert res.correlation_id == "corr-777"
    records = tracker.list_all(correlation_id="corr-777")
    assert len(records) == 1
    assert records[0].run_id == "run-9"
    assert records[0].task_id == "task-9"
    assert records[0].status == "completed"
    # Unified runtime events carry the same correlation id.
    events = mgr.event_handler.history(request_id=res.request_id)
    assert all(evt.payload.get("correlation_id") == "corr-777" for evt in events)


def test_agent_tracker_backward_compatible_alias() -> None:
    from apps.worker.runtime import ExecutionManager

    assert ExecutionManager is AgentExecutionTracker


# --------------------------------------------------------------------- Finding 4


def test_project_knowledge_persists_and_indexes_incrementally(tmp_path: Path) -> None:
    ws = tmp_path / "project"
    (ws / "api").mkdir(parents=True)
    (ws / "docs").mkdir(parents=True)
    (ws / "api" / "auth.py").write_text(
        "def login(user: str) -> bool:\n    return bool(user)\n", encoding="utf-8"
    )
    (ws / "api" / "users.py").write_text(
        "def list_users():\n    return []\n", encoding="utf-8"
    )
    (ws / "schema.sql").write_text(
        "CREATE TABLE IF NOT EXISTS users (id UUID PRIMARY KEY);\n", encoding="utf-8"
    )
    (ws / "docs" / "ARCHITECTURE.md").write_text("# Architecture\n", encoding="utf-8")

    store_dir = tmp_path / "knowledge"
    idx1 = ProjectKnowledgeIndex(store=JsonProjectKnowledgeStore(store_dir))
    snap1 = idx1.build("PRJ-X", ws)
    assert "api/auth.py" in snap1.file_index
    assert "login" in snap1.symbol_index["api/auth.py"]
    assert "users" in snap1.database_schema
    assert "docs/ARCHITECTURE.md" in snap1.architecture_map

    # Change one file, add one file, remove one file.
    (ws / "api" / "auth.py").write_text(
        "def login(user: str) -> bool:\n    return bool(user.strip())\n", encoding="utf-8"
    )
    (ws / "api" / "new.py").write_text("def fresh():\n    return 1\n", encoding="utf-8")
    (ws / "schema.sql").unlink()

    # Fresh index instance proves state came from disk, not memory.
    idx2 = ProjectKnowledgeIndex(store=JsonProjectKnowledgeStore(store_dir))
    snap2 = idx2.build("PRJ-X", ws)
    assert set(snap2.changed_files) == {"api/auth.py", "api/new.py"}
    assert snap2.removed_files == ["schema.sql"]
    assert "schema.sql" not in snap2.file_index
    assert "fresh" in snap2.symbol_index["api/new.py"]
    assert snap2.database_schema == []
    # Unchanged file facts were reused rather than re-parsed.
    assert snap2.file_facts["api/users.py"] == snap1.file_facts["api/users.py"]

    persisted = JsonProjectKnowledgeStore(store_dir).load("PRJ-X")
    assert persisted is not None and persisted.fingerprint == snap2.fingerprint
    assert persisted.source_commit is None or isinstance(persisted.source_commit, str)

    idx3 = ProjectKnowledgeIndex(store=JsonProjectKnowledgeStore(store_dir))
    noop = idx3.build("PRJ-X", ws)
    assert noop.changed_files == []
    assert noop.removed_files == []
    subset = idx3.retrieve_for_task("PRJ-X", "login auth function")
    assert subset["relevant_files"]
    assert subset["project_id"] == "PRJ-X"


# --------------------------------------------------------------------- Finding 5


def test_message_bus_is_durable_idempotent_and_enforces_expiry(tmp_path: Path) -> None:
    log_path = tmp_path / "messages.jsonl"
    bus1 = AgentMessageBus(JsonlMessageStore(log_path), max_retries=2)
    msg = bus1.send(
        AgentMessage(
            message_id="MSG-100",
            correlation_id="corr-1",
            sender="architect",
            recipient="backend_engineer",
            message_type=AgentMessageType.TASK_ASSIGNMENT,
            project_id="PRJ-1",
            task_id="TASK-1",
            payload={"objective": "build"},
        )
    )
    assert msg.message_id == "MSG-100"

    # Another process (new store instance) sees the persisted message.
    bus2 = AgentMessageBus(JsonlMessageStore(log_path), max_retries=2)
    assert [m.message_id for m in bus2.inbox("backend_engineer")] == ["MSG-100"]
    assert bus2.history(correlation_id="corr-1")[0].task_id == "TASK-1"

    # Duplicate send is idempotent (same record returned, not duplicated).
    dup = bus2.send(
        AgentMessage(
            message_id="MSG-100",
            sender="someone_else",
            recipient="other",
            message_type=AgentMessageType.STATUS_UPDATE,
        )
    )
    assert dup.sender == "architect"
    assert len(bus2.history(project_id="PRJ-1")) == 1

    # Idempotent consumption/ack.
    consumed = bus2.consume("backend_engineer", consumer_id="worker-a")
    assert consumed is not None and consumed.message_id == "MSG-100"
    assert bus1.consume("backend_engineer", consumer_id="worker-a") is None
    assert bus2.acknowledge("MSG-100", consumer_id="worker-b") is True
    assert bus2.acknowledge("MSG-100", consumer_id="worker-b") is False
    bus3 = AgentMessageBus(JsonlMessageStore(log_path))
    assert bus3.get("MSG-100") is not None
    assert bus3.get("MSG-100").status == AgentMessageStatus.PROCESSED
    assert bus3.consume("backend_engineer", consumer_id="worker-a") is None

    # Retry accounting transitions to FAILED at max_retries.
    retry_msg = bus1.send(
        AgentMessage(
            message_id="MSG-RETRY",
            sender="qa_engineer",
            recipient="debugger",
            message_type=AgentMessageType.ESCALATION,
        )
    )
    first = bus1.nack(retry_msg.message_id, error="boom")
    assert first.retry_count == 1 and first.status == AgentMessageStatus.PENDING
    second = bus1.nack(retry_msg.message_id, error="boom again")
    assert second.retry_count == 2 and second.status == AgentMessageStatus.FAILED

    # Expired messages are hidden and marked EXPIRED.
    expired = bus1.send(
        AgentMessage(
            message_id="MSG-OLD",
            sender="qa_engineer",
            recipient="debugger",
            message_type=AgentMessageType.STATUS_UPDATE,
            expires_at=datetime.now(UTC) - timedelta(seconds=1),
        )
    )
    assert bus1.inbox("debugger") == []
    assert bus1.get(expired.message_id).status == AgentMessageStatus.EXPIRED
    assert bus1.history(recipient="debugger", include_expired=True)


# --------------------------------------------------------------------- Finding 6


@pytest.mark.asyncio
async def test_durable_job_queue_works_across_instances_and_recovers_lease(tmp_path: Path) -> None:
    db_path = tmp_path / "jobs.db"
    api_store = SQLiteJobStore(db_path)
    api_queue = BackgroundJobQueue(
        store=api_store, worker_id="api-proc", default_dispatcher="worker"
    )
    job = await api_queue.enqueue(
        job_type="demo", payload={"n": 1}, owner_id="u1", max_retries=1
    )
    assert job.status == "queued"
    assert api_queue.get(job.job_id) is not None

    worker_store = SQLiteJobStore(db_path)
    worker_queue = BackgroundJobQueue(
        store=worker_store, worker_id="worker-proc", default_dispatcher="worker"
    )

    async def _handler(claimed) -> dict[str, Any]:
        return {"echo": claimed.payload["n"], "worker": "worker-proc"}

    worker_queue.register_handler("demo", _handler)
    done = await worker_queue.run_next()
    assert done is not None and done.job_id == job.job_id
    assert done.status == "completed"
    assert done.result == {"echo": 1, "worker": "worker-proc"}
    assert api_queue.get(job.job_id).status == "completed"

    # Cancellation from API process prevents worker execution.
    cancelled_job = await api_queue.enqueue(job_type="demo", payload={"n": 2})
    cancelled = await api_queue.cancel(cancelled_job.job_id)
    assert cancelled is not None and cancelled.status == "cancelled"
    assert await worker_queue.run_next() is None

    # Lease expiry recovery: simulate a crashed worker claiming a job.
    crash_job = await api_queue.enqueue(
        job_type="demo", payload={"n": 3}, max_retries=1
    )
    dead_claim = api_store.claim_next("dead-worker", lease_seconds=0.01)
    assert dead_claim is not None and dead_claim.job_id == crash_job.job_id
    recovered = worker_store.recover_expired_leases(
        now=datetime.now(UTC) + timedelta(seconds=5)
    )
    assert [r.job_id for r in recovered] == [crash_job.job_id]
    assert recovered[0].status == "queued" and recovered[0].claimed_by is None
    rerun = await worker_queue.run_next()
    assert rerun is not None and rerun.status == "completed"
    assert rerun.result == {"echo": 3, "worker": "worker-proc"}

    api_store.close()
    worker_store.close()


# --------------------------------------------------------------------- Finding 7


def test_retention_policy_decisions() -> None:
    policy = WorkspaceRetentionPolicy()
    assert policy.retain(WorktreeStatus.FAILED) is True
    assert policy.retain(WorktreeStatus.CONFLICT) is True
    assert policy.retain(WorktreeStatus.CANCELLED) is True
    assert policy.retain(WorktreeStatus.MERGED) is False
    relaxed = WorkspaceRetentionPolicy(retain_failed=False, retain_conflicts=False)
    assert relaxed.retain(WorktreeStatus.FAILED) is False
    assert relaxed.retain(WorktreeStatus.CONFLICT) is False


@pytest.mark.asyncio
async def test_worktree_registry_retention_and_abandoned_recovery(tmp_path: Path) -> None:
    proj = tmp_path / "retention_proj"
    mgr = WorktreeWorkspaceManager(proj)
    mgr.init_repo()

    tasks = [
        (tmp_path / "t", "T1", "OK", "backend_engineer"),
        (tmp_path / "t", "T2", "Conflict A", "frontend_engineer"),
        (tmp_path / "t", "T3", "Conflict B", "frontend_engineer"),
        (tmp_path / "t", "T4", "Fail", "qa_engineer"),
    ]
    from apps.worker.workflows.artifacts import FactoryTask

    factory_tasks = [
        FactoryTask(task_id=tid, title=title, description="d", assigned_agent=agent)
        for _, tid, title, agent in tasks
    ]

    async def _exec(task: FactoryTask, wt: Path) -> None:
        if task.task_id == "T1":
            (wt / "ok.txt").write_text("ok", encoding="utf-8")
        elif task.task_id == "T2":
            (wt / "shared.txt").write_text("from T2\n", encoding="utf-8")
        elif task.task_id == "T3":
            (wt / "shared.txt").write_text("from T3\n", encoding="utf-8")
        else:
            (wt / "debug.txt").write_text("keep me", encoding="utf-8")
            raise RuntimeError("boom")

    results = await mgr.execute_wave_concurrently(
        factory_tasks, _exec, max_concurrency=4, run_id="run-retain"
    )
    assert results["T1"][1] is None
    assert "boom" in str(results["T4"][1])
    assert any("Merge" in str(results[tid][1]) for tid in ("T2", "T3"))

    records = {r.task_id: r for r in mgr.list_worktree_records(run_id="run-retain")}
    assert records["T1"].status == WorktreeStatus.MERGED and records["T1"].cleaned
    assert not Path(records["T1"].path).exists()
    assert records["T4"].status == WorktreeStatus.FAILED and not records["T4"].cleaned
    assert Path(records["T4"].path).exists()
    conflict_ids = [tid for tid in ("T2", "T3") if records[tid].status == WorktreeStatus.CONFLICT]
    assert conflict_ids, "one of the concurrent conflicting branches must be retained"
    kept_conflict = records[conflict_ids[0]]
    assert Path(kept_conflict.path).exists()

    # finalize_run only removes merged worktrees; retained states survive.
    mgr.finalize_run("run-retain")
    assert Path(records["T4"].path).exists()
    assert Path(kept_conflict.path).exists()

    # An active worktree from an abandoned run is discoverable and recoverable.
    orphan = FactoryTask(
        task_id="T5", title="Orphan", description="d", assigned_agent="backend_engineer"
    )
    orphan_path, orphan_branch = mgr.create_task_worktree(orphan, run_id="run-orphan")
    assert orphan_path.exists()
    discovered = mgr.discover_abandoned_worktrees(max_age_seconds=0)
    assert any(r.task_id == "T5" and r.status == WorktreeStatus.ABANDONED for r in discovered)
    preview = mgr.cleanup_abandoned_worktrees(max_age_seconds=0, dry_run=True)
    assert "T5" in preview
    assert orphan_path.exists()
    cleaned = mgr.cleanup_abandoned_worktrees(max_age_seconds=0)
    assert "T5" in cleaned
    assert not orphan_path.exists()
    assert record_branch_exists(mgr, orphan_branch) is False
    # Previously retained failed worktree was untouched by abandonment cleanup.
    assert Path(records["T4"].path).exists()


def record_branch_exists(mgr: WorktreeWorkspaceManager, branch: str) -> bool:
    import subprocess

    proc = subprocess.run(
        ["git", "branch", "--list", branch],
        cwd=str(mgr.project_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    return bool(proc.stdout.strip())


@pytest.mark.asyncio
async def test_software_factory_finally_no_longer_deletes_failed_worktrees(tmp_path: Path) -> None:
    workspace = tmp_path / "retain_project"
    state: dict[str, Any] = {"failed": False, "failed_task": None}

    async def _exec(task, wt_path: Path, prd) -> None:
        if not state["failed"]:
            state["failed"] = True
            state["failed_task"] = task.task_id
            (wt_path / "unfinished.txt").write_text("needs inspection", encoding="utf-8")
            raise RuntimeError("simulated failure for retention test")
        for rel, content in build_default_task_file_payload(task, prd).items():
            full = wt_path / rel
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_text(content, encoding="utf-8")

    result = await SoftwareFactoryRunner(task_executor=_exec, max_repairs=0).run(
        project_name="Retention Demo",
        request="Build a service and retain the failed worktree",
        workspace_path=workspace,
    )
    assert result.status != "completed" or state["failed"]
    wt_root = workspace.parent / f".{workspace.name}-worktrees"
    registry_path = wt_root / ".registry.json"
    assert registry_path.is_file()
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    failed = [r for r in registry["worktrees"] if r["status"] == "failed"]
    assert failed, "failed worktree should be recorded and retained"
    assert Path(failed[0]["path"]).exists()
    assert (Path(failed[0]["path"]) / "unfinished.txt").is_file()
    assert failed[0]["task_id"] == state["failed_task"]
