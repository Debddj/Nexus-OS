"""Smoke tests for Nexus OS repository structure, Phase 0 deliverables, API, and contracts."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from main import app as api_app
from pydantic import ValidationError

from apps.voice.agent import VoiceAgent
from apps.voice.stt import TranscriptSegment
from apps.worker.execution import WorkflowDefinition, WorkflowNodeSpec
from packages.agent_registry import AgentEntry, AgentRegistry
from packages.contracts import (
    AgentTaskRequest,
    AgentTaskResult,
    EventEnvelope,
    PermissionCheckRequest,
    PermissionDecision,
    PermissionOutcome,
    TaskStatus,
    ToolInvocationRequest,
)
from packages.model_registry import ModelEntry, ModelRegistry

ROOT = Path(__file__).resolve().parent.parent


def test_required_directories_exist() -> None:
    expected_dirs = [
        "apps/web/app",
        "apps/web/components",
        "apps/web/features",
        "apps/web/hooks",
        "apps/web/services",
        "apps/api/routers",
        "apps/api/auth",
        "apps/api/database",
        "apps/api/services",
        "apps/api/schemas",
        "apps/worker/orchestration",
        "apps/worker/graphs",
        "apps/worker/agents",
        "apps/worker/execution",
        "apps/worker/workflows",
        "apps/voice/sessions",
        "apps/voice/stt",
        "apps/voice/tts",
        "apps/voice/interruption",
        "packages/agent_registry",
        "packages/model_registry",
        "packages/memory",
        "packages/tools",
        "packages/mcp",
        "packages/sandbox",
        "packages/media",
        "packages/provider_adapters",
        "packages/contracts",
        "packages/evaluations",
        "infrastructure/docker",
        "infrastructure/database",
        "infrastructure/litellm",
        "infrastructure/monitoring",
        "infrastructure/deployment",
        "workspaces/projects",
        "storage/assets",
        "storage/documents",
        "storage/exports",
        "tests",
        "docs/phase-0",
    ]
    for rel_path in expected_dirs:
        assert (ROOT / rel_path).is_dir(), f"Missing directory: {rel_path}"


def test_phase0_deliverables_exist() -> None:
    expected_files = [
        "docs/phase-0/system-requirements.md",
        "docs/phase-0/architecture.md",
        "docs/phase-0/development-standards.md",
        "docs/phase-0/database-design.md",
        "docs/phase-0/development-environment.md",
        "docs/phase-0/git-workflow.md",
        "infrastructure/database/schema.sql",
        "infrastructure/litellm/config.yaml",
    ]
    for rel_path in expected_files:
        assert (ROOT / rel_path).is_file(), f"Missing deliverable: {rel_path}"


def test_api_health_endpoint() -> None:
    client = TestClient(api_app)
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert data["service"] == "nexus-os-api"


def test_pydantic_contracts_validation() -> None:
    req = AgentTaskRequest(
        agent_id="coder",
        workspace_id="default",
        prompt="Create FastAPI health check",
    )
    assert req.agent_id == "coder"

    with pytest.raises(ValidationError):
        AgentTaskRequest(
            agent_id="INVALID_AGENT",
            workspace_id="default",
            prompt="bad agent id",
        )

    res = AgentTaskResult(
        task_id=req.task_id,
        agent_id=req.agent_id,
        status=TaskStatus.COMPLETED,
        summary="Done",
    )
    assert res.status == TaskStatus.COMPLETED

    perm_req = PermissionCheckRequest(
        actor_id="coder",
        action="workspace:write",
        resource="workspaces/projects/demo",
    )
    perm_dec = PermissionDecision(decision=PermissionOutcome.ALLOW, reason="Scoped workspace")
    assert perm_req.action == "workspace:write"
    assert perm_dec.decision == PermissionOutcome.ALLOW

    tool_req = ToolInvocationRequest(
        tool_name="file_write",
        agent_id="coder",
        workspace_id="default",
    )
    assert tool_req.timeout_seconds == 30

    event = EventEnvelope(event_type="agent.status", payload={"status": "idle"})
    assert event.source == "nexus-os"


def test_voice_and_worker_and_registries() -> None:
    agent = VoiceAgent()
    session = agent.create_session("sess-1")
    assert session.active is True
    handled = agent.handle_transcript(TranscriptSegment(text="hello nexus"))
    assert handled["received_text"] == "hello nexus"

    workflow = WorkflowDefinition(
        workflow_id="wf-1",
        name="demo",
        nodes=[WorkflowNodeSpec(node_id="n1", label="plan")],
    )
    assert [node.label for node in workflow.nodes] == ["plan"]

    agents = AgentRegistry()
    agents.register(AgentEntry(id="a1", name="Planner", role="orchestrator"))
    assert agents.get("a1") is not None

    models = ModelRegistry()
    models.register(
        ModelEntry(
            id="claude-sonnet-4",
            provider="anthropic",
            litellm_model="anthropic/claude-sonnet-4-20250514",
        )
    )
    assert models.get("claude-sonnet-4") is not None
