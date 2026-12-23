"""Phase 6 tests: Durable Workflow Engine, crash recovery, 9 error strategies, 5-mode scheduler, and API."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from auth.security import generate_session_token, hash_password, hash_session_token
from config import settings
from database import db_manager
from database.models import Base, DurableWorkflow, Session, User
from fastapi.testclient import TestClient
from main import app
from services.events import event_bus
from services.models import model_service
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session as SyncSession

from apps.worker.execution import (
    DEFAULT_SOFTWARE_DEV_STAGES,
    ERROR_RECOVERY_MAP,
    RESPONSIBILITY_MATRIX,
    ClassifiedWorkflowError,
    DurableWorkflowEngine,
    DurableWorkflowRecord,
    ErrorType,
    InMemoryDurableStore,
    RecoveryAction,
    ScheduleSpec,
    TriggerType,
    WorkflowCategory,
    WorkflowScheduler,
    WorkflowStatus,
    build_recovery_plan,
)


@pytest.mark.parametrize(
    ("error_type", "expected_action"),
    [
        (ErrorType.NETWORK_TIMEOUT, RecoveryAction.RETRY_WITH_BACKOFF),
        (ErrorType.RATE_LIMIT, RecoveryAction.WAIT_AND_RETRY),
        (ErrorType.MODEL_UNAVAILABLE, RecoveryAction.SWITCH_PROVIDER),
        (ErrorType.INVALID_MODEL_OUTPUT, RecoveryAction.RETRY_WITH_CORRECTION),
        (ErrorType.TOOL_FAILURE, RecoveryAction.RE_EVALUATE_INVOCATION),
        (ErrorType.SANDBOX_FAILURE, RecoveryAction.RECREATE_SANDBOX),
        (ErrorType.REPEATED_TEST_FAILURE, RecoveryAction.ASSIGN_DEBUGGER),
        (ErrorType.MISSING_USER_INFO, RecoveryAction.ASK_USER),
        (ErrorType.PERMISSION_DENIED, RecoveryAction.REQUEST_APPROVAL),
    ],
)
def test_all_9_error_classification_strategies(
    error_type: ErrorType,
    expected_action: RecoveryAction,
) -> None:
    assert ERROR_RECOVERY_MAP[error_type] == expected_action
    plan = build_recovery_plan(ClassifiedWorkflowError(error_type, "simulated failure"), attempt=2)
    assert plan.error_type == error_type
    assert plan.action == expected_action
    if error_type == ErrorType.REPEATED_TEST_FAILURE:
        assert plan.target_agent == "debugger"
    if error_type == ErrorType.PERMISSION_DENIED:
        assert plan.pause_status == WorkflowStatus.PAUSED_APPROVAL
    if error_type == ErrorType.MISSING_USER_INFO:
        assert plan.pause_status == WorkflowStatus.PAUSED_MANUAL


def test_responsibility_matrix_avoids_duplicate_ownership() -> None:
    assert RESPONSIBILITY_MATRIX["durable_lifecycle"] == "temporal_engine"
    assert RESPONSIBILITY_MATRIX["outer_retry_backoff_and_recovery"] == "temporal_engine"
    assert RESPONSIBILITY_MATRIX["stage_internal_reasoning"] == "langgraph"
    assert set(WorkflowCategory) == {
        WorkflowCategory.SHORT_RUNNING,
        WorkflowCategory.LONG_RUNNING,
        WorkflowCategory.SCHEDULED,
    }


@pytest.mark.asyncio
async def test_durable_pause_resume_retry_and_crash_recovery() -> None:
    store = InMemoryDurableStore()
    executed: list[str] = []
    fail_once = {"development": True}

    async def _runner(stage: str, _rec: DurableWorkflowRecord) -> dict:
        executed.append(stage)
        if stage == "development" and fail_once["development"]:
            fail_once["development"] = False
            raise ClassifiedWorkflowError(ErrorType.NETWORK_TIMEOUT, "temporary network timeout")
        return {"ok": True, "stage": stage}

    engine = DurableWorkflowEngine(store=store, stage_runner=_runner, max_stage_retries=2)

    # Approval gate pauses before 'review', after retrying transient failure in 'development'
    paused = await engine.start(
        workflow_type="software_development",
        stages=list(DEFAULT_SOFTWARE_DEV_STAGES),
        approval_stages=["review"],
    )
    assert paused.status == WorkflowStatus.PAUSED_APPROVAL
    assert paused.current_stage == "review"
    assert "development" in paused.completed_actions
    assert any(f.error_type == "network_timeout" for f in paused.failures)

    executed_before = len(executed)
    resumed = await engine.resume(paused.execution_id, approved=True)
    assert resumed.status == WorkflowStatus.COMPLETED
    assert resumed.progress_pct == 100.0
    # Only 'review' ran after resume — completed stages were NOT re-run
    assert executed[executed_before:] == ["review"]

    # Simulate abrupt system shutdown mid-workflow and verify recovery from checkpoint
    stuck = DurableWorkflowRecord(
        execution_id="dwf_crash_001",
        workflow_type="software_development",
        current_stage="testing",
        status=WorkflowStatus.PAUSED_SHUTDOWN,
        progress_pct=66.7,
        completed_actions=["requirement_analysis", "architecture", "planning", "development"],
        pending_actions=["testing", "review"],
        checkpoint={"stage_outputs": {"development": {"ok": True}}},
    )
    await store.save(stuck)
    executed.clear()
    recovered = await engine.recover_interrupted()
    assert len(recovered) == 1
    assert recovered[0].status == WorkflowStatus.COMPLETED
    assert executed == ["testing", "review"]


def test_scheduler_all_5_trigger_types() -> None:
    sched = WorkflowScheduler()
    now = datetime(2026, 12, 19, 9, 0, tzinfo=UTC)

    s_one = sched.register(
        ScheduleSpec(workflow_id="w1", trigger_type=TriggerType.ONE_TIME, run_at=now - timedelta(seconds=5))
    )
    s_rep = sched.register(
        ScheduleSpec(workflow_id="w2", trigger_type=TriggerType.REPEATING, interval_seconds=60)
    )
    s_time = sched.register(
        ScheduleSpec(workflow_id="w3", trigger_type=TriggerType.TIME_BASED, daily_hour_utc=9)
    )
    s_evt = sched.register(
        ScheduleSpec(workflow_id="w4", trigger_type=TriggerType.EVENT_BASED, event_name="repo.pushed")
    )
    s_dep = sched.register(
        ScheduleSpec(
            workflow_id="w5",
            trigger_type=TriggerType.DEPENDENCY_BASED,
            depends_on_execution_id="dwf_upstream",
        )
    )

    due = {
        s.schedule_id
        for s in sched.evaluate_due(
            now=now,
            emitted_events=["repo.pushed"],
            completed_execution_ids={"dwf_upstream"},
        )
    }
    assert due == {s_one.schedule_id, s_rep.schedule_id, s_time.schedule_id, s_evt.schedule_id, s_dep.schedule_id}

    sched.mark_triggered(s_one.schedule_id, now=now)
    sched.mark_triggered(s_dep.schedule_id, now=now)
    sched.mark_triggered(s_rep.schedule_id, now=now)
    due_later = {s.schedule_id for s in sched.evaluate_due(now=now + timedelta(seconds=30))}
    assert s_one.schedule_id not in due_later
    assert s_dep.schedule_id not in due_later
    assert s_rep.schedule_id not in due_later
    due_after_interval = {s.schedule_id for s in sched.evaluate_due(now=now + timedelta(seconds=61))}
    assert s_rep.schedule_id in due_after_interval


@contextmanager
def _phase6_client(tmp_path: Path) -> Iterator[tuple[TestClient, str, str]]:
    db_file = tmp_path / "phase6_api.db"
    async_url = f"sqlite+aiosqlite:///{db_file}"
    sync_url = f"sqlite:///{db_file}"
    sync_engine = create_engine(sync_url)
    Base.metadata.create_all(sync_engine)
    with SyncSession(sync_engine) as s:
        u1 = User(
            email="auto@nexus.local",
            username="auto_user",
            password_hash=hash_password("AutoPass!1234"),
            role="admin",
        )
        s.add(u1)
        s.flush()
        tok = generate_session_token()
        s.add(
            Session(
                user_id=u1.id,
                token_hash=hash_session_token(tok, settings.NEXUS_SECRET_KEY),
                expires_at=datetime.now(UTC) + timedelta(hours=24),
                status="active",
                scope="user",
            )
        )
        s.commit()

    orig_url = db_manager.database_url
    orig_seed = settings.NEXUS_ADMIN_PASSWORD
    db_manager.database_url = async_url
    settings.NEXUS_ADMIN_PASSWORD = "AdminBootstrap!1234"
    model_service.reset_runtime_state()
    event_bus.clear_history()
    try:
        with TestClient(app) as client:
            yield client, tok, sync_url
    finally:
        model_service.reset_runtime_state()
        event_bus.clear_history()
        if db_manager.is_initialized:
            asyncio.run(db_manager.shutdown())
        settings.NEXUS_ADMIN_PASSWORD = orig_seed
        db_manager.database_url = orig_url
        sync_engine.dispose()


def test_workflows_api_end_to_end_and_recovery(tmp_path: Path) -> None:
    with _phase6_client(tmp_path) as (client, tok, sync_url):
        assert client.get("/api/v1/workflows/meta").status_code == 401
        h = {"Authorization": f"Bearer {tok}"}

        meta = client.get("/api/v1/workflows/meta", headers=h)
        assert meta.status_code == 200
        assert meta.json()["responsibility_matrix"]["durable_lifecycle"] == "temporal_engine"

        # Save visual React Flow definition
        def_res = client.post(
            "/api/v1/workflows/definitions",
            headers=h,
            json={
                "name": "Nightly Factory",
                "category": "scheduled",
                "trigger_type": "repeating",
                "nodes": [
                    {"node_id": "n1", "node_type": "agent", "label": "Plan", "agent_id": "project_planner"},
                    {"node_id": "n2", "node_type": "approval", "label": "Approve", "approval_required": True},
                ],
                "edges": [{"source": "n1", "target": "n2"}],
            },
        )
        assert def_res.status_code == 201
        wf_id = def_res.json()["workflow_id"]
        assert any(d["workflow_id"] == wf_id for d in client.get("/api/v1/workflows/definitions", headers=h).json())

        # Start durable execution with approval pause, then resume
        start_res = client.post(
            "/api/v1/workflows/executions",
            headers=h,
            json={
                "workflow_type": "software_development",
                "stages": ["plan", "build", "deploy"],
                "approval_stages": ["deploy"],
            },
        )
        assert start_res.status_code == 200
        ex = start_res.json()
        assert ex["status"] == "paused_approval"
        assert ex["current_stage"] == "deploy"
        resumed = client.post(
            f"/api/v1/workflows/executions/{ex['execution_id']}/resume",
            headers=h,
            json={"approved": True},
        )
        assert resumed.status_code == 200
        assert resumed.json()["status"] == "completed"

        # Simulate shutdown in DB and recover via /recover
        sync_engine = create_engine(sync_url)
        try:
            with SyncSession(sync_engine) as s:
                row = s.execute(
                    select(DurableWorkflow).where(DurableWorkflow.execution_id == ex["execution_id"])
                ).scalar_one()
                row.status = "paused_shutdown"
                row.pending_actions_json = ["verify"]
                row.current_stage = "verify"
                s.commit()
        finally:
            sync_engine.dispose()

        rec_res = client.post("/api/v1/workflows/recover", headers=h)
        assert rec_res.status_code == 200
        recovered = rec_res.json()
        assert len(recovered) == 1
        assert recovered[0]["status"] == "completed"

        # Register schedule
        sch_res = client.post(
            "/api/v1/workflows/schedules",
            headers=h,
            json={
                "workflow_id": wf_id,
                "trigger_type": "repeating",
                "config": {"interval_seconds": 3600},
            },
        )
        assert sch_res.status_code == 201
        assert len(client.get("/api/v1/workflows/schedules", headers=h).json()) == 1
