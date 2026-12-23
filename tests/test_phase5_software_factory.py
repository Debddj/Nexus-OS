"""Phase 5 tests: Agent Registry, 17 specialists, PRD, ADRs, DAG, Git worktrees, QA, repair, review, delivery, API."""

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
from database.models import Approval, Base, FactoryRun, Session, User
from fastapi.testclient import TestClient
from main import app
from services.events import event_bus
from services.models import model_service
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session as SyncSession

from apps.worker.agents.supervisor import SupervisorAgent
from apps.worker.graphs.state import IntentCategory, NexusState
from apps.worker.workflows import (
    ArchitectAgent,
    CodeReviewerAgent,
    FactoryTask,
    ProductManagerAgent,
    ProjectPlannerAgent,
    SecurityAuditorAgent,
    SoftwareFactoryRunner,
    TaskDependencyGraph,
)
from apps.worker.workflows.factory_agents import build_default_task_file_payload
from packages.agent_registry import (
    AgentCategory,
    AgentDefinition,
    AgentEntry,
    AgentRegistry,
    build_default_registry,
)


def test_agent_registry_17_specialists_and_tool_restrictions() -> None:
    reg = build_default_registry()
    all_agents = reg.list_all()
    assert len(all_agents) == 17

    mgmt = {a.agent_id for a in reg.list_by_category(AgentCategory.MANAGEMENT)}
    dev = {a.agent_id for a in reg.list_by_category(AgentCategory.DEVELOPMENT)}
    qa = {a.agent_id for a in reg.list_by_category(AgentCategory.QA)}

    assert mgmt == {
        "ceo_supervisor",
        "product_manager",
        "architect",
        "researcher",
        "project_planner",
    }
    assert dev == {
        "frontend_engineer",
        "backend_engineer",
        "database_engineer",
        "ai_ml_engineer",
        "devops_engineer",
        "mobile_engineer",
    }
    assert qa == {
        "qa_engineer",
        "debugger",
        "code_reviewer",
        "security_auditor",
        "performance_engineer",
        "release_manager",
    }

    for agent in all_agents:
        assert isinstance(agent, AgentDefinition)
        assert agent.system_instructions
        assert agent.default_model
        assert agent.evaluation_criteria
        assert agent.max_execution_time_seconds > 0
        assert agent.token_budget > 0

    # Tool & permission restrictions
    assert reg.has_tool_access("frontend_engineer", "browser") is True
    assert reg.has_tool_access("frontend_engineer", "docker") is False
    assert reg.has_permission("code_reviewer", "read") is True
    assert reg.has_permission("code_reviewer", "workspace_write") is False
    assert reg.has_permission("devops_engineer", "sensitive") is True
    for qa_id in qa:
        assert reg.get(qa_id).independent_evaluator is True

    # Backward-compatible AgentEntry
    reg.register(AgentEntry(id="legacy_helper", name="Legacy", role="Helper", tools=["filesystem"]))
    assert reg.get("legacy_helper") is not None


def test_supervisor_dynamically_selects_from_custom_registry() -> None:
    custom = AgentRegistry(
        [
            AgentDefinition(
                agent_id="custom_planner",
                name="Custom Planner",
                description="Plans",
                role="Planner",
                category=AgentCategory.MANAGEMENT,
                system_instructions="Plan tasks",
                capabilities=["planning"],
                fallback_agent_id="custom_coder",
            ),
            AgentDefinition(
                agent_id="custom_coder",
                name="Custom Coder",
                description="Codes",
                role="Backend",
                category=AgentCategory.DEVELOPMENT,
                system_instructions="Write code",
                capabilities=["backend"],
            ),
            AgentDefinition(
                agent_id="custom_reviewer",
                name="Custom Reviewer",
                description="Reviews",
                role="Reviewer",
                category=AgentCategory.QA,
                system_instructions="Review code",
                capabilities=["code_review"],
            ),
        ]
    )
    sup = SupervisorAgent(registry=custom)
    wf, agents, _reason = sup.select_workflow(
        NexusState(user_request="Build API", intent=IntentCategory.SOFTWARE_DEVELOPMENT.value)
    )
    assert wf == "software_factory"
    assert agents == ["custom_planner", "custom_coder", "custom_reviewer"]


def test_prd_architecture_and_dag_validation() -> None:
    pm = ProductManagerAgent()
    prd = pm.generate_prd(project_name="TaskTracker", request="Build a personal task tracker API")
    md = prd.to_markdown()
    for heading in (
        "1. Product Overview",
        "2. Problem Statement",
        "3. Target Users",
        "4. Functional Requirements",
        "5. Non-Functional Requirements",
        "6. User Stories",
        "7. Acceptance Criteria",
        "8. Constraints",
        "9. Out-of-Scope Features",
    ):
        assert heading in md

    arch = ArchitectAgent().generate_architecture(prd)
    assert len(arch.adrs) >= 2
    assert len(arch.api_specifications) >= 2
    assert "ADR-001" in arch.to_markdown()

    planner = ProjectPlannerAgent()
    tasks = planner.decompose(prd, arch)
    dag = TaskDependencyGraph(tasks)
    info = dag.classify()
    assert set(info["independent"]) == {"TASK_001", "TASK_002", "TASK_003", "TASK_004"}
    assert info["sequential"] == ["TASK_005"]
    assert set(info["parallel"]) == {"TASK_001", "TASK_002", "TASK_003", "TASK_004"}
    assert info["blocked"] == ["TASK_005"]
    assert info["integration"] == ["TASK_005"]

    # Cannot start dependent task before prerequisites complete
    with pytest.raises(RuntimeError, match="Cannot start 'TASK_005'"):
        dag.mark_status("TASK_005", "running")

    # Cycle detection
    with pytest.raises(ValueError, match="cycle"):
        TaskDependencyGraph(
            [
                FactoryTask(task_id="A", title="A", description="A", assigned_agent="backend_engineer", dependencies=["B"]),
                FactoryTask(task_id="B", title="B", description="B", assigned_agent="backend_engineer", dependencies=["A"]),
            ]
        )

    # Conflict detection on overlapping owned_paths
    conflict_tasks = planner.decompose(prd, arch, include_conflict_demo=True)
    conflict_dag = TaskDependencyGraph(conflict_tasks)
    conflicts = conflict_dag.detect_conflicts()
    assert any(c.path == "source/app.py" for c in conflicts)


@pytest.mark.asyncio
async def test_software_factory_end_to_end_worktrees_tests_and_delivery(tmp_path: Path) -> None:
    workspace = tmp_path / "demo_project"
    events: list[str] = []

    async def _on_event(evt: str, _payload: dict[str, Any]) -> None:
        events.append(evt)

    runner = SoftwareFactoryRunner(event_callback=_on_event)
    result = await runner.run(
        project_name="Inventory Core",
        request="Create a validated inventory tracking backend with tests",
        workspace_path=workspace,
    )
    assert result.status == "completed"
    assert result.test_summary is not None
    assert result.test_summary.all_passed is True
    assert result.test_summary.total_passed == 2
    assert result.security_report is not None and result.security_report.passed is True
    assert result.code_review is not None and result.code_review.approved is True
    assert result.delivery is not None
    assert result.delivery.preview_ready is True
    assert result.delivery.deployment_approval_required is True
    assert len(result.delivery.commit_history) >= 4

    for d in ("source", "tests", "documentation", "deployment", "configuration"):
        assert (workspace / d).is_dir()
    for doc in (
        "README.md",
        "ARCHITECTURE.md",
        "API_DOCUMENTATION.md",
        "TEST_REPORT.md",
        "SECURITY_REPORT.md",
    ):
        assert (workspace / doc).is_file()
    assert (workspace / "documentation" / "PRD.md").is_file()
    assert "factory.wave_started" in events
    assert "factory.completed" in events


@pytest.mark.asyncio
async def test_factory_repair_loop_and_security_gate(tmp_path: Path) -> None:
    # 1. Failing implementation repaired automatically on attempt 1
    ws_repair = tmp_path / "repair_project"

    async def _buggy_executor(task: FactoryTask, wt_path: Path, prd) -> None:
        files = build_default_task_file_payload(task, prd)
        if task.assigned_agent == "backend_engineer":
            files["source/app.py"] = files["source/app.py"].replace(
                '"status": "active"', '"status": "broken"'
            )
        for rel, content in files.items():
            full = wt_path / rel
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_text(content, encoding="utf-8")

    async def _repair_fn(diagnostic, workspace: Path, _attempt: int) -> str:
        app_py = workspace / "source" / "app.py"
        app_py.write_text(
            app_py.read_text(encoding="utf-8").replace('"status": "broken"', '"status": "active"'),
            encoding="utf-8",
        )
        return f"Fixed {diagnostic.affected_component} status literal"

    repaired = await SoftwareFactoryRunner(
        task_executor=_buggy_executor,
        repair_handler=_repair_fn,
        max_repairs=2,
    ).run(
        project_name="Repair Demo",
        request="Build a service that needs debugging",
        workspace_path=ws_repair,
    )
    assert repaired.status == "completed"
    assert len(repaired.repair_attempts) == 1
    assert repaired.repair_attempts[0].retest_passed is True

    # 2. Persistent failure escalates after max_repairs
    ws_esc = tmp_path / "escalate_project"

    async def _noop_repair(_diag, _ws: Path, _attempt: int) -> str:
        return "Attempted fix without resolving assertion"

    escalated = await SoftwareFactoryRunner(
        task_executor=_buggy_executor,
        repair_handler=_noop_repair,
        max_repairs=1,
    ).run(
        project_name="Escalate Demo",
        request="Build a service with persistent failure",
        workspace_path=ws_esc,
    )
    assert escalated.status == "escalated"
    assert len(escalated.repair_attempts) == 1
    assert escalated.escalation_reason is not None

    # 3. Security audit blocks release on critical finding (eval / hardcoded key)
    ws_sec = tmp_path / "insecure_project"
    (ws_sec / "source").mkdir(parents=True)
    (ws_sec / "source" / "app.py").write_text(
        'API_KEY = "sk-1234567890abcdefghijklmnop"\nresult = eval("1+1")\n',
        encoding="utf-8",
    )
    sec_report = SecurityAuditorAgent().audit(ws_sec)
    assert sec_report.passed is False
    assert any(f.severity == "critical" for f in sec_report.findings)
    rev_report = CodeReviewerAgent().review(
        ws_sec,
        ProductManagerAgent().generate_prd(project_name="Sec", request="test"),
        sec_report,
    )
    assert rev_report.approved is False


@contextmanager
def _phase5_client(tmp_path: Path) -> Iterator[tuple[TestClient, str, str]]:
    db_file = tmp_path / "phase5_api.db"
    async_url = f"sqlite+aiosqlite:///{db_file}"
    sync_url = f"sqlite:///{db_file}"

    sync_engine = create_engine(sync_url)
    Base.metadata.create_all(sync_engine)
    with SyncSession(sync_engine) as s:
        u1 = User(
            email="builder@nexus.local",
            username="builder",
            password_hash=hash_password("BuilderPass!1234"),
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
    orig_ws = settings.NEXUS_WORKSPACES_ROOT
    db_manager.database_url = async_url
    settings.NEXUS_ADMIN_PASSWORD = "AdminBootstrap!1234"
    settings.NEXUS_WORKSPACES_ROOT = str(tmp_path / "workspaces")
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
        settings.NEXUS_WORKSPACES_ROOT = orig_ws
        settings.NEXUS_ADMIN_PASSWORD = orig_seed
        db_manager.database_url = orig_url
        sync_engine.dispose()


def test_factory_api_registry_prd_gate_and_delivery(tmp_path: Path) -> None:
    with _phase5_client(tmp_path) as (client, tok, sync_url):
        assert client.get("/api/v1/factory/registry").status_code == 401
        headers = {"Authorization": f"Bearer {tok}"}

        reg_res = client.get("/api/v1/factory/registry", headers=headers)
        assert reg_res.status_code == 200
        assert len(reg_res.json()) == 17

        qa_res = client.get("/api/v1/factory/registry?category=qa", headers=headers)
        assert qa_res.status_code == 200
        assert len(qa_res.json()) == 6

        # Pause at PRD review gate
        start_res = client.post(
            "/api/v1/factory/runs",
            headers=headers,
            json={
                "project_name": "NotesAPI",
                "request": "Build a personal notes API with validation",
                "pause_for_prd_review": True,
            },
        )
        assert start_res.status_code == 202
        paused = start_res.json()
        assert paused["status"] == "awaiting_prd_review"
        run_id = paused["run_id"]

        # Approve PRD and execute full software factory pipeline
        approve_res = client.post(
            f"/api/v1/factory/runs/{run_id}/approve-prd",
            headers=headers,
        )
        assert approve_res.status_code == 200
        done = approve_res.json()
        assert done["status"] == "completed"
        assert done["test_summary"]["all_passed"] is True
        assert done["security_report"]["passed"] is True
        assert done["code_review"]["approved"] is True
        assert done["delivery"]["preview_ready"] is True
        assert done["approval_id"] is not None

        sync_engine = create_engine(sync_url)
        try:
            with SyncSession(sync_engine) as s:
                row = s.execute(select(FactoryRun).where(FactoryRun.run_id == run_id)).scalar_one()
                assert row.status == "completed"
                appr = s.execute(
                    select(Approval).where(Approval.id == uuid.UUID(done["approval_id"]))
                ).scalar_one()
                assert appr.action == "factory:deploy_preview"
                assert appr.status == "pending"
        finally:
            sync_engine.dispose()
