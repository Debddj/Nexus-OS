"""Tests verifying Improvements 1–6."""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.worker.workflows.project_knowledge import ProjectKnowledgeIndex
from apps.worker.workflows.project_lifecycle import (
    STAGE_ORDER,
    ProjectLifecycleState,
    ProjectStage,
)
from packages.contracts.agent_messages import (
    AgentMessage,
    AgentMessageBus,
    AgentMessageType,
)
from packages.evaluations.dev_loop import evaluate_execution
from packages.execution_runtime import (
    ExecutionContext,
    ExecutionRequest,
    ExecutionTarget,
    ResourceManager,
    UnifiedExecutionManager,
)


@pytest.mark.asyncio
async def test_improvement1_and_5_unified_runtime_and_resource_scheduler() -> None:
    rm = ResourceManager(
        max_concurrent_model_requests=1,
        max_active_sandboxes=1,
        max_cpu_load_pct=101.0,
    )
    mgr = UnifiedExecutionManager(resource_manager=rm)

    async def _agent_handler(req: ExecutionRequest) -> dict:
        return {"ok": True, "op": req.operation}

    mgr.register_handler(ExecutionTarget.AGENT, _agent_handler)

    # Normal execution succeeds and emits evaluation + events
    res = await mgr.execute(
        ExecutionRequest(
            target=ExecutionTarget.AGENT,
            operation="design_api",
            context=ExecutionContext(agent_id="backend_engineer", permission_level="workspace_write"),
            required_permission="workspace_write",
        )
    )
    assert res.status == "completed"
    assert res.evaluation is not None and res.evaluation["passed"] is True
    assert len(mgr.event_handler.history(request_id=res.request_id)) >= 2

    # Sensitive op without approval pauses for approval
    sens = await mgr.execute(
        ExecutionRequest(
            target=ExecutionTarget.AGENT,
            operation="deploy_prod",
            context=ExecutionContext(agent_id="devops_engineer", permission_level="sensitive"),
            required_permission="sensitive",
            approval_granted=False,
        )
    )
    assert sens.status == "approval_required"

    # Permission ceiling denies write from read-only context
    denied = await mgr.execute(
        ExecutionRequest(
            target=ExecutionTarget.AGENT,
            operation="write_file",
            context=ExecutionContext(agent_id="code_reviewer", permission_level="read"),
            required_permission="workspace_write",
        )
    )
    assert denied.status == "denied"

    # Resource manager throttles rate-limited provider & budget exhaustion
    rm.mark_rate_limited("gemini", cooldown_seconds=30.0)
    throttled = await mgr.execute(
        ExecutionRequest(
            target=ExecutionTarget.AGENT,
            operation="generate",
            preferred_provider="gemini",
            context=ExecutionContext(agent_id="backend_engineer"),
        )
    )
    assert throttled.status == "throttled"

    budget_block = await mgr.execute(
        ExecutionRequest(
            target=ExecutionTarget.AGENT,
            operation="expensive_call",
            estimated_cost_usd=5.0,
            context=ExecutionContext(agent_id="architect", model_budget_remaining_usd=1.0),
        )
    )
    assert budget_block.status == "throttled"


def test_improvement2_evaluation_driven_dev_loop() -> None:
    arch_bad = evaluate_execution(
        role="architect",
        input_request="Design architecture",
        expected_result="Complete spec",
        actual_result={"system_architecture": "layers"},
    )
    assert arch_bad.passed is False
    assert arch_bad.quality_score < 0.7
    assert any("adrs" in d for d in arch_bad.identified_deficiencies)

    qa_bad = evaluate_execution(
        role="qa_engineer",
        input_request="Run pytest",
        expected_result="All passed",
        actual_result={"all_passed": False, "total_failed": 2},
    )
    assert qa_bad.passed is False
    assert qa_bad.recovery_recommendation == "assign_debugger"

    dbg_bad = evaluate_execution(
        role="debugger",
        input_request="Fix failing test",
        expected_result="Fix without regressions",
        actual_result={"retest_passed": True, "regressions_introduced": True},
    )
    assert dbg_bad.passed is False
    assert dbg_bad.recovery_recommendation == "revert_and_apply_minimal_patch"


def test_improvement3_project_knowledge_index(tmp_path: Path) -> None:
    ws = tmp_path / "proj"
    (ws / "api").mkdir(parents=True)
    (ws / "docs").mkdir(parents=True)
    (ws / "api" / "auth.py").write_text(
        'from fastapi import APIRouter\nrouter = APIRouter()\n@router.post("/login")\ndef login():\n    return {"ok": True}\n',
        encoding="utf-8",
    )
    (ws / "schema.sql").write_text("CREATE TABLE IF NOT EXISTS users (id UUID PRIMARY KEY);\n", encoding="utf-8")
    (ws / "docs" / "ARCHITECTURE.md").write_text("# Architecture\n", encoding="utf-8")

    pki = ProjectKnowledgeIndex()
    snap = pki.build("PRJ_001", ws)
    assert "api/auth.py" in snap.file_index
    assert "login" in snap.symbol_index["api/auth.py"]
    assert any(ep["path"] == "/login" and ep["method"] == "POST" for ep in snap.api_map)
    assert "users" in snap.database_schema
    assert "docs/ARCHITECTURE.md" in snap.architecture_map

    subset = pki.retrieve_for_task("PRJ_001", "login auth route")
    assert subset["relevant_files"][0]["path"] == "api/auth.py"


def test_improvement4_agent_communication_contracts() -> None:
    bus = AgentMessageBus()
    msg = bus.send(
        AgentMessage(
            message_id="MSG_001",
            sender="architect",
            recipient="backend_engineer",
            message_type=AgentMessageType.TASK_ASSIGNMENT,
            project_id="PRJ_001",
            task_id="TASK_001",
            payload={
                "objective": "Implement authentication API",
                "architecture_reference": "ADR-002",
                "acceptance_criteria": ["User can log in"],
            },
        )
    )
    assert msg.message_id == "MSG_001"
    assert len(bus.inbox("backend_engineer")) == 1
    assert bus.history(project_id="PRJ_001", task_id="TASK_001")[0].sender == "architect"


def test_improvement6_project_lifecycle_10_states() -> None:
    assert len(STAGE_ORDER) == 10
    lc = ProjectLifecycleState(project_id="PRJ_001", name="Nexus Demo")
    for stage in STAGE_ORDER[1:]:
        lc.transition(stage, actor="ceo_supervisor", note=f"Entering {stage.value}")
    assert lc.current_stage == ProjectStage.MAINTENANCE
    assert len(lc.history) == 9

    # Maintenance can iterate back to DEVELOPMENT
    lc.transition(ProjectStage.DEVELOPMENT, actor="backend_engineer", note="v2 feature")
    assert lc.current_stage == ProjectStage.DEVELOPMENT

    # Illegal jump rejected
    with pytest.raises(ValueError, match="Invalid project transition"):
        lc.transition(ProjectStage.DEPLOYED)
