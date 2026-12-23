"""Phase 4 tests: Central Intelligence, LangGraph orchestration, loops, HITL, checkpoints, and API."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from auth.security import generate_session_token, hash_password, hash_session_token
from config import settings
from database import db_manager
from database.models import (
    Approval,
    Base,
    OrchestrationCheckpoint,
    OrchestrationRun,
    Session,
    User,
)
from fastapi.testclient import TestClient
from main import app
from services.events import event_bus
from services.models import model_service
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session as SyncSession

from apps.worker.agents.supervisor import SupervisorAgent
from apps.worker.graphs.nexus_graph import NexusOrchestrationGraph
from apps.worker.graphs.state import (
    AutonomyLevel,
    IntentCategory,
    NexusState,
    RecoveryStrategy,
)
from apps.worker.orchestration.checkpointer import InMemoryCheckpointer
from apps.worker.orchestration.context import ContextAssembler
from apps.worker.orchestration.hitl import (
    HumanResumePayload,
    apply_human_resume,
    build_escalation_interrupt,
)
from apps.worker.orchestration.intelligence import CentralIntelligence
from apps.worker.orchestration.intent import IntentClassifier
from apps.worker.orchestration.loops import LoopGuard


@pytest.mark.parametrize(
    ("prompt", "expected_category", "expected_permission", "expected_approval"),
    [
        ("Explain how Kubernetes works.", IntentCategory.CHAT, "read", False),
        (
            "Create a Kubernetes deployment configuration for my backend.",
            IntentCategory.SOFTWARE_DEVELOPMENT,
            "workspace_write",
            False,
        ),
        (
            "Research vector database benchmarks for RAG.",
            IntentCategory.RESEARCH,
            "read",
            False,
        ),
        (
            "Debug the failing test traceback in auth service.",
            IntentCategory.DEBUGGING,
            "workspace_write",
            False,
        ),
        (
            "Draft a blog article announcing Nexus OS.",
            IntentCategory.CONTENT_GENERATION,
            "workspace_write",
            False,
        ),
        (
            "Schedule a cron automation every morning.",
            IntentCategory.AUTOMATION,
            "workspace_write",
            False,
        ),
        (
            "List the files in the directory.",
            IntentCategory.FILE_OPERATION,
            "read",
            False,
        ),
        (
            "Edit the file config.yaml.",
            IntentCategory.FILE_OPERATION,
            "workspace_write",
            False,
        ),
        (
            "Deploy my application to my server.",
            IntentCategory.SYSTEM_CONTROL,
            "sensitive",
            True,
        ),
        (
            "Create a sprint milestone for phase 4.",
            IntentCategory.PROJECT_MANAGEMENT,
            "workspace_write",
            False,
        ),
        (
            "Show project status.",
            IntentCategory.PROJECT_MANAGEMENT,
            "read",
            False,
        ),
    ],
)
def test_intent_classifier_all_categories(
    prompt: str,
    expected_category: IntentCategory,
    expected_permission: str,
    expected_approval: bool,
) -> None:
    classifier = IntentClassifier()
    result = classifier.classify(prompt)
    assert result.category == expected_category
    assert result.required_permission == expected_permission
    assert result.requires_approval is expected_approval
    if expected_category == IntentCategory.SYSTEM_CONTROL:
        assert result.autonomy_level == AutonomyLevel.SUPERVISED
    assert 0.0 <= result.confidence <= 1.0


@pytest.mark.asyncio
async def test_context_assembler_bounds_slices() -> None:
    async def _provider(
        _req: str, _conv: str | None, _proj: str | None, _user: str | None
    ) -> dict[str, Any]:
        return {
            "conversation": [{"role": "user", "content": f"m{i}"} for i in range(30)],
            "memories": [{"text": f"mem{i}"} for i in range(20)],
            "recent_executions": [{"id": i} for i in range(15)],
            "available_models": [{"model_id": f"mdl{i}"} for i in range(25)],
            "available_tools": [{"identifier": f"t{i}"} for i in range(25)],
            "project": {"id": "p1", "name": "Nexus"},
            "permissions": {"role": "admin"},
        }

    assembler = ContextAssembler(
        provider=_provider,
        max_conversation_messages=5,
        max_memories=3,
        max_recent_executions=4,
        max_models=6,
        max_tools=7,
    )
    assembled = await assembler.assemble(user_request="Build an API")
    assert len(assembled.conversation) == 5
    assert assembled.conversation[0]["content"] == "m25"
    assert len(assembled.memories) == 3
    assert len(assembled.recent_executions) == 4
    assert len(assembled.available_models) == 6
    assert len(assembled.available_tools) == 7
    assert assembled.item_counts == {
        "conversation": 5,
        "memories": 3,
        "recent_executions": 4,
        "available_models": 6,
        "available_tools": 7,
    }


def test_supervisor_workflow_plan_and_fallback_adjustment() -> None:
    sup = SupervisorAgent()
    state = NexusState(
        user_request="Implement a FastAPI endpoint for health metrics",
        intent=IntentCategory.SOFTWARE_DEVELOPMENT.value,
        intent_detail={"required_permission": "workspace_write"},
    )
    workflow_type, agents, reason = sup.select_workflow(state)
    assert workflow_type == "software_factory"
    assert agents == ["project_planner", "backend_engineer", "code_reviewer"]
    assert "software_factory" in reason

    state = state.model_copy(update={"workflow_type": workflow_type, "assigned_agents": agents})
    plan = sup.create_execution_plan(state)
    assert plan.version == 1
    assert len(plan.steps) == 3
    state = state.model_copy(update={"execution_plan": plan.model_dump(mode="json")})

    agent_id, delegation_reason = sup.decide_delegation(state)
    assert agent_id == "project_planner"
    assert "project_planner" in delegation_reason

    adjusted = sup.adjust_plan(state, RecoveryStrategy.FALLBACK_AGENT)
    assert adjusted.version == 2
    assert adjusted.steps[1].agent_id == "debugger"


@pytest.mark.asyncio
async def test_langgraph_chat_and_software_factory_flows() -> None:
    events: list[tuple[str, dict[str, Any]]] = []

    async def _on_event(event_type: str, _state: NexusState, payload: dict[str, Any]) -> None:
        events.append((event_type, payload))

    cp = InMemoryCheckpointer()
    ci = CentralIntelligence(checkpointer=cp, event_callback=_on_event)
    assert ci.graph.engine_name == "langgraph"

    chat_state = await ci.process_request("Explain how Kubernetes works.", source="chat")
    assert chat_state.status == "completed"
    assert chat_state.intent == IntentCategory.CHAT.value
    assert chat_state.workflow_type == "conversational"
    assert chat_state.final_response
    assert chat_state.step_count >= 9

    dev_state = await ci.process_request(
        "Implement a FastAPI authentication endpoint with unit tests",
        source="chat",
    )
    assert dev_state.status == "completed"
    assert dev_state.intent == IntentCategory.SOFTWARE_DEVELOPMENT.value
    assert dev_state.workflow_type == "software_factory"
    assert len(dev_state.completed_tasks) == 3
    assert dev_state.evaluation.get("satisfied") is True

    ckpts = await ci.list_thread_checkpoints(dev_state.thread_id)
    assert len(ckpts) >= 10
    steps = [c.step_number for c in ckpts]
    assert steps == sorted(steps, reverse=True)
    assert any(evt == "orchestration.delegated" for evt, _ in events)
    assert any(evt == "orchestration.completed" for evt, _ in events)


@pytest.mark.asyncio
async def test_langgraph_clarification_interrupt_and_resume() -> None:
    cp = InMemoryCheckpointer()
    ci = CentralIntelligence(checkpointer=cp)

    paused = await ci.process_request("Build an app")
    assert paused.status == "waiting_human_input"
    assert paused.clarification_required is True
    assert paused.pending_interrupt is not None
    assert paused.pending_interrupt["interrupt_type"] == "clarification"

    resumed = await ci.resume_thread(
        paused.thread_id,
        HumanResumePayload(response_type="input", answer="FastAPI + Next.js"),
    )
    assert resumed.status == "completed"
    assert resumed.clarification_required is False
    assert resumed.metadata.get("clarification_answer") == "FastAPI + Next.js"
    assert "FastAPI + Next.js" in resumed.execution_plan.get("objective", "")

    ckpts = await ci.list_thread_checkpoints(paused.thread_id)
    step_numbers = [c.step_number for c in ckpts]
    assert len(step_numbers) == len(set(step_numbers)), "step_number must be strictly unique"
    assert step_numbers == sorted(step_numbers, reverse=True)


@pytest.mark.asyncio
async def test_langgraph_approval_interrupt_approve_and_reject() -> None:
    created_approvals: list[tuple[str, str]] = []

    async def _create_approval(_state: NexusState, action: str, reason: str) -> str:
        created_approvals.append((action, reason))
        return f"appr_{len(created_approvals)}"

    cp = InMemoryCheckpointer()
    ci = CentralIntelligence(checkpointer=cp, approval_creator=_create_approval)

    # Approve path
    paused_ok = await ci.process_request("Deploy my application to my server.")
    assert paused_ok.status == "waiting_approval"
    assert paused_ok.approval_required is True
    assert paused_ok.approval_id == "appr_1"
    assert len(paused_ok.completed_tasks) == 0

    resumed_ok = await ci.resume_thread(
        paused_ok.thread_id,
        HumanResumePayload(response_type="approval", approved=True, decision_note="Go ahead"),
    )
    assert resumed_ok.status == "completed"
    assert resumed_ok.approval_status == "approved"
    assert len(resumed_ok.completed_tasks) == 1

    # Reject path
    paused_no = await ci.process_request("Deploy my application to my server.")
    assert paused_no.status == "waiting_approval"
    assert paused_no.approval_id == "appr_2"

    resumed_no = await ci.resume_thread(
        paused_no.thread_id,
        HumanResumePayload(response_type="approval", approved=False, decision_note="Hold"),
    )
    assert resumed_no.status == "cancelled"
    assert resumed_no.approval_status == "rejected"
    assert len(resumed_no.completed_tasks) == 0


@pytest.mark.asyncio
async def test_decision_loop_recovery_and_escalation() -> None:
    attempts: list[tuple[int, str | None]] = []

    async def _flaky_handler(state: NexusState) -> dict[str, Any]:
        attempts.append((state.loop_iteration, state.current_agent))
        if state.loop_iteration < 2:
            return {
                "completed_tasks": [],
                "failed_tasks": [{"title": "unit_tests", "error": "transient failure"}],
                "error": "transient failure",
                "summary": "Tests failed",
            }
        return {
            "completed_tasks": [{"title": "unit_tests", "status": "completed"}],
            "failed_tasks": [],
            "error": None,
            "summary": "Recovered on iteration 2",
        }

    graph = NexusOrchestrationGraph(
        checkpointer=InMemoryCheckpointer(),
        execution_handler=_flaky_handler,
    )
    recovered = await graph.run(
        NexusState(
            user_request="Implement a FastAPI caching layer with tests",
            max_iterations=3,
        )
    )
    assert recovered.status == "completed"
    assert recovered.loop_iteration == 2
    assert recovered.recovery_strategy == RecoveryStrategy.ADJUST_PLAN.value
    assert len(attempts) == 3

    async def _always_fail(_state: NexusState) -> dict[str, Any]:
        return {
            "completed_tasks": [],
            "failed_tasks": [{"title": "unit_tests", "error": "persistent failure"}],
            "error": "persistent failure",
            "tokens_used_delta": 100,
        }

    escalating_graph = NexusOrchestrationGraph(
        checkpointer=InMemoryCheckpointer(),
        execution_handler=_always_fail,
    )
    escalated = await escalating_graph.run(
        NexusState(
            user_request="Implement a FastAPI caching layer with tests",
            max_iterations=2,
        )
    )
    assert escalated.status == "waiting_approval"
    assert escalated.recovery_strategy == RecoveryStrategy.ESCALATE.value
    assert escalated.pending_interrupt is not None
    assert escalated.pending_interrupt["interrupt_type"] == "escalation"


def test_loop_guard_limits_and_escalation_resume() -> None:
    guard = LoopGuard()
    s_iter = NexusState(loop_iteration=3, max_iterations=3)
    res_iter = guard.check(s_iter)
    assert res_iter.allow_continue is False and res_iter.escalate is True

    s_time = NexusState(
        started_at=datetime.now(UTC) - timedelta(seconds=600),
        max_execution_seconds=300,
    )
    res_time = guard.check(s_time)
    assert res_time.allow_continue is False and "time" in res_time.reason.lower()

    s_tok = NexusState(tokens_used=60000, max_token_budget=50000)
    res_tok = guard.check(s_tok)
    assert res_tok.allow_continue is False and "token" in res_tok.reason.lower()

    # Escalation resume with approved=True or selected_option="Retry once more" bumps max_iterations
    esc_interrupt = build_escalation_interrupt(
        node_name="human_review",
        question="Retry?",
        reason="max iterations",
    )
    paused = NexusState(
        max_iterations=2,
        pending_interrupt=esc_interrupt.model_dump(mode="json"),
        status="waiting_approval",
    )
    resumed_opt = apply_human_resume(
        paused,
        HumanResumePayload(response_type="escalation", selected_option="Retry once more"),
    )
    assert resumed_opt.approval_status == "approved"
    assert resumed_opt.max_iterations == 3

    resumed_bool = apply_human_resume(
        paused,
        HumanResumePayload(response_type="escalation", approved=True),
    )
    assert resumed_bool.approval_status == "approved"
    assert resumed_bool.max_iterations == 3


@contextmanager
def _phase4_client(tmp_path: Path) -> Iterator[tuple[TestClient, str, str, str]]:
    """Spin up TestClient with isolated SQLite DB and two authenticated users."""
    db_file = tmp_path / "phase4_api.db"
    async_url = f"sqlite+aiosqlite:///{db_file}"
    sync_url = f"sqlite:///{db_file}"

    sync_engine = create_engine(sync_url)
    Base.metadata.create_all(sync_engine)

    with SyncSession(sync_engine) as s:
        u1 = User(
            email="owner@nexus.local",
            username="owner",
            password_hash=hash_password("OwnerPass!1234"),
            role="admin",
        )
        u2 = User(
            email="other@nexus.local",
            username="other",
            password_hash=hash_password("OtherPass!1234"),
            role="user",
        )
        s.add_all([u1, u2])
        s.flush()
        u1_id = str(u1.id)

        tok1 = generate_session_token()
        tok2 = generate_session_token()
        expires = datetime.now(UTC) + timedelta(hours=24)
        s.add_all(
            [
                Session(
                    user_id=u1.id,
                    token_hash=hash_session_token(tok1, settings.NEXUS_SECRET_KEY),
                    expires_at=expires,
                    status="active",
                    scope="user",
                ),
                Session(
                    user_id=u2.id,
                    token_hash=hash_session_token(tok2, settings.NEXUS_SECRET_KEY),
                    expires_at=expires,
                    status="active",
                    scope="user",
                ),
            ]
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
            yield client, tok1, tok2, sync_url
            _ = u1_id
    finally:
        model_service.reset_runtime_state()
        event_bus.clear_history()
        if db_manager.is_initialized:
            asyncio.run(db_manager.shutdown())
        settings.NEXUS_ADMIN_PASSWORD = orig_seed
        db_manager.database_url = orig_url
        sync_engine.dispose()


def test_orchestration_api_end_to_end(tmp_path: Path) -> None:
    with _phase4_client(tmp_path) as (client, tok1, tok2, sync_url):
        # 401 when unauthenticated
        assert (
            client.post("/api/v1/orchestration/classify", json={"text": "hello"}).status_code
            == 401
        )
        assert client.get("/api/v1/orchestration/runs").status_code == 401

        h1 = {"Authorization": f"Bearer {tok1}"}
        h2 = {"Authorization": f"Bearer {tok2}"}

        # /classify
        cls_res = client.post(
            "/api/v1/orchestration/classify",
            headers=h1,
            json={"text": "Deploy my application to my server."},
        )
        assert cls_res.status_code == 200
        cls_body = cls_res.json()
        assert cls_body["category"] == "SYSTEM_CONTROL"
        assert cls_body["requires_approval"] is True
        assert cls_body["required_permission"] == "sensitive"

        # Chat run (200 completed) + events check
        recent_before = len(event_bus.recent_events(limit=200))
        chat_res = client.post(
            "/api/v1/orchestration/runs",
            headers=h1,
            json={"user_request": "Explain how Kubernetes works.", "source": "chat"},
        )
        assert chat_res.status_code == 200
        chat_body = chat_res.json()
        assert chat_body["status"] == "completed"
        assert chat_body["engine"] == "langgraph"
        thread_id = chat_body["thread_id"]

        emitted = event_bus.recent_events(limit=200)[recent_before:]
        orch_events = [e for e in emitted if str(e.get("event_type", "")).startswith("orchestration.")]
        assert any(e["event_type"] == "orchestration.completed" for e in orch_events)
        for wire in orch_events:
            assert {
                "event_id",
                "event_type",
                "task_id",
                "agent_id",
                "timestamp",
                "payload",
            }.issubset(wire.keys())

        # List, get, checkpoints
        runs_res = client.get("/api/v1/orchestration/runs", headers=h1)
        assert runs_res.status_code == 200
        assert any(r["thread_id"] == thread_id for r in runs_res.json())

        get_res = client.get(f"/api/v1/orchestration/runs/{thread_id}", headers=h1)
        assert get_res.status_code == 200
        assert get_res.json()["thread_id"] == thread_id

        ckpt_res = client.get(f"/api/v1/orchestration/runs/{thread_id}/checkpoints", headers=h1)
        assert ckpt_res.status_code == 200
        ckpts = ckpt_res.json()
        assert len(ckpts) >= 9
        nums = [c["step_number"] for c in ckpts]
        assert nums == sorted(nums, reverse=True)

        # User isolation
        assert client.get(f"/api/v1/orchestration/runs/{thread_id}", headers=h2).status_code == 404
        assert (
            client.get(f"/api/v1/orchestration/runs/{thread_id}/checkpoints", headers=h2).status_code
            == 404
        )

        # Resuming completed run returns 409
        conflict_res = client.post(
            f"/api/v1/orchestration/runs/{thread_id}/resume",
            headers=h1,
            json={"response_type": "input", "answer": "too late"},
        )
        assert conflict_res.status_code == 409

        # Clarification HITL (202 -> resume -> 200)
        vague_res = client.post(
            "/api/v1/orchestration/runs",
            headers=h1,
            json={"user_request": "Build an app"},
        )
        assert vague_res.status_code == 202
        vague_body = vague_res.json()
        assert vague_body["status"] == "waiting_human_input"
        resumed_vague = client.post(
            f"/api/v1/orchestration/runs/{vague_body['thread_id']}/resume",
            headers=h1,
            json={"response_type": "input", "answer": "Next.js + FastAPI"},
        )
        assert resumed_vague.status_code == 200
        assert resumed_vague.json()["status"] == "completed"

        # Sensitive approval HITL (202 -> DB Approval pending -> approve -> 200 & Approval updated)
        sens_res = client.post(
            "/api/v1/orchestration/runs",
            headers=h1,
            json={"user_request": "Deploy my application to my server."},
        )
        assert sens_res.status_code == 202
        sens_body = sens_res.json()
        assert sens_body["status"] == "waiting_approval"
        approval_id = sens_body["approval_id"]
        assert approval_id is not None

        sync_engine = create_engine(sync_url)
        try:
            with SyncSession(sync_engine) as s:
                appr = s.execute(
                    select(Approval).where(Approval.id == uuid.UUID(approval_id))
                ).scalar_one()
                assert appr.status == "pending"
                assert appr.decision == "pending"
        finally:
            sync_engine.dispose()

        # Other user cannot resume
        assert (
            client.post(
                f"/api/v1/orchestration/runs/{sens_body['thread_id']}/resume",
                headers=h2,
                json={"response_type": "approval", "approved": True},
            ).status_code
            == 404
        )

        # Owner approves
        approved_res = client.post(
            f"/api/v1/orchestration/runs/{sens_body['thread_id']}/resume",
            headers=h1,
            json={
                "response_type": "approval",
                "approved": True,
                "decision_note": "Approved for staging deploy",
            },
        )
        assert approved_res.status_code == 200
        assert approved_res.json()["status"] == "completed"

        sync_engine = create_engine(sync_url)
        try:
            with SyncSession(sync_engine) as s:
                appr = s.execute(
                    select(Approval).where(Approval.id == uuid.UUID(approval_id))
                ).scalar_one()
                assert appr.status == "approved"
                assert appr.decision == "approved"
                assert appr.decision_note == "Approved for staging deploy"
                assert appr.decided_at is not None

                runs_count = len(s.execute(select(OrchestrationRun)).scalars().all())
                ckpts_count = len(s.execute(select(OrchestrationCheckpoint)).scalars().all())
                assert runs_count == 3
                assert ckpts_count >= 25
        finally:
            sync_engine.dispose()

        # Reject path
        sens_rej = client.post(
            "/api/v1/orchestration/runs",
            headers=h1,
            json={"user_request": "Deploy my application to my server."},
        )
        assert sens_rej.status_code == 202
        rej_body = sens_rej.json()
        rej_res = client.post(
            f"/api/v1/orchestration/runs/{rej_body['thread_id']}/resume",
            headers=h1,
            json={"response_type": "approval", "approved": False, "decision_note": "Denied"},
        )
        assert rej_res.status_code == 200
        assert rej_res.json()["status"] == "cancelled"

        sync_engine = create_engine(sync_url)
        try:
            with SyncSession(sync_engine) as s:
                appr = s.execute(
                    select(Approval).where(Approval.id == uuid.UUID(rej_body["approval_id"]))
                ).scalar_one()
                assert appr.status == "rejected"
                assert appr.decision == "rejected"
        finally:
            sync_engine.dispose()
