"""Phase 7 integration tests: chat, project/task, and orchestration memory hooks."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import pytest
from auth.security import generate_session_token, hash_session_token
from config import settings
from database import db_manager
from database.models import Conversation, Project, Session, User
from fastapi.testclient import TestClient
from main import app
from services.events import event_bus
from services.models import model_service
from services.orchestration import (
    _build_db_context_provider,
    _ingest_orchestration_task_memories,
)

import services.memory as memory_service
from apps.worker.graphs.state import NexusState
from packages.provider_adapters import ModelRequest, ModelResponse


class _RecordingGateway:
    model_aliases: ClassVar[dict[str, str]] = {}

    def __init__(self) -> None:
        self.requests: list[ModelRequest] = []

    async def generate(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        prompt = request.prompt or ""
        if not prompt and request.messages:
            prompt = request.messages[-1].content
        return ModelResponse(
            model=request.model if request.model != "auto" else "claude-sonnet-4",
            provider="stub",
            content=f"Stub response: {prompt}",
            prompt_tokens=4,
            completion_tokens=2,
            total_tokens=6,
            cost_usd=0.0,
            latency_ms=1.0,
        )


@contextmanager
def _phase7_client() -> Iterator[tuple[TestClient, _RecordingGateway, str, str, str, str]]:
    orig_url = db_manager.database_url
    orig_gateway = model_service.gateway
    orig_seed = settings.NEXUS_ADMIN_PASSWORD
    db_manager.database_url = "sqlite+aiosqlite:///:memory:"
    settings.NEXUS_ADMIN_PASSWORD = "AdminBootstrap!1234"
    model_service.reset_runtime_state()
    gateway = _RecordingGateway()
    model_service.gateway = gateway  # type: ignore[assignment]
    event_bus.clear_history()

    tok1 = generate_session_token()
    tok2 = generate_session_token()
    try:
        with TestClient(app) as client:
            assert client.portal is not None
            client.portal.call(db_manager.create_all_tables)

            async def _seed() -> tuple[str, str]:
                async with db_manager.session() as s:
                    owner = User(
                        email="integration-owner@nexus.local",
                        username="integration_owner",
                        password_hash="argon2id$placeholder",
                        role="admin",
                    )
                    other = User(
                        email="integration-other@nexus.local",
                        username="integration_other",
                        password_hash="argon2id$placeholder",
                        role="user",
                    )
                    s.add_all([owner, other])
                    await s.flush()
                    expires = datetime.now(UTC) + timedelta(hours=24)
                    s.add_all(
                        [
                            Session(
                                user_id=owner.id,
                                token_hash=hash_session_token(tok1, settings.NEXUS_SECRET_KEY),
                                expires_at=expires,
                                status="active",
                                scope="user",
                            ),
                            Session(
                                user_id=other.id,
                                token_hash=hash_session_token(tok2, settings.NEXUS_SECRET_KEY),
                                expires_at=expires,
                                status="active",
                                scope="user",
                            ),
                        ]
                    )
                    return str(owner.id), str(other.id)

            owner_id, other_id = client.portal.call(_seed)
            yield client, gateway, tok1, tok2, owner_id, other_id
    finally:
        model_service.gateway = orig_gateway
        model_service.reset_runtime_state()
        event_bus.clear_history()
        settings.NEXUS_ADMIN_PASSWORD = orig_seed
        db_manager.database_url = orig_url


def _memory_events(event_type: str) -> list[dict[str, Any]]:
    return [
        event
        for event in event_bus.recent_events(limit=0)
        if event.get("event_type") == event_type
    ]


def _project_slug(client: TestClient, project_id: str) -> str:
    async def _load() -> str:
        async with db_manager.session() as s:
            row = await s.get(Project, uuid.UUID(project_id))
            return row.slug if row is not None else ""

    return client.portal.call(_load)  # type: ignore[union-attr]


def _conversation_project_id(client: TestClient, conversation_id: str) -> str | None:
    async def _load() -> str | None:
        async with db_manager.session() as s:
            row = await s.get(Conversation, uuid.UUID(conversation_id))
            return str(row.project_id) if row is not None and row.project_id else None

    return client.portal.call(_load)  # type: ignore[union-attr]


def test_chat_memory_context_project_scoping_and_extraction() -> None:
    with _phase7_client() as (client, gateway, tok1, tok2, owner_id, other_id):
        h1 = {"Authorization": f"Bearer {tok1}"}
        h2 = {"Authorization": f"Bearer {tok2}"}
        _ = (owner_id, other_id)

        project_a = client.post(
            "/api/v1/projects", headers=h1, json={"name": "Alpha Chat Project"}
        ).json()
        project_b = client.post(
            "/api/v1/projects", headers=h2, json={"name": "Beta Chat Project"}
        ).json()

        personal_res = client.post(
            "/api/v1/memory",
            headers=h1,
            json={
                "content": "I prefer tabs over spaces for TypeScript formatting",
                "type": "personal",
            },
        )
        assert personal_res.status_code == 201
        project_mem_res = client.post(
            "/api/v1/memory",
            headers=h1,
            json={
                "content": "Project Alpha architecture uses FastAPI and PostgreSQL with pgvector",
                "type": "project",
                "project_id": project_a["id"],
                "scope": "project",
            },
        )
        assert project_mem_res.status_code == 201

        # Personal memory is injected into the chat system prompt.
        gateway.requests.clear()
        chat_res = client.post(
            "/api/v1/chat/completions",
            headers=h1,
            json={
                "message": "Should I use tabs over spaces for TypeScript formatting?",
                "model_id": "auto",
            },
        )
        assert chat_res.status_code == 200
        prompts = [request.system_prompt or "" for request in gateway.requests]
        assert any("tabs over spaces" in prompt for prompt in prompts)
        assert all("Project Alpha architecture" not in prompt for prompt in prompts)

        # Project-scoped memory is injected when a visible project is provided.
        gateway.requests.clear()
        chat_res = client.post(
            "/api/v1/chat/completions",
            headers=h1,
            json={
                "message": "How does FastAPI PostgreSQL pgvector fit together?",
                "project_id": project_a["id"],
                "model_id": "auto",
            },
        )
        assert chat_res.status_code == 200
        system_prompt = gateway.requests[-1].system_prompt or ""
        assert "Project Alpha architecture" in system_prompt
        assert (
            _conversation_project_id(client, chat_res.json()["conversation_id"])
            == project_a["id"]
        )

        # Project slug resolves to the project UUID for the owner.
        slug = _project_slug(client, project_a["id"])
        assert slug
        gateway.requests.clear()
        chat_res = client.post(
            "/api/v1/chat/completions",
            headers=h1,
            json={
                "message": "Hello there, quick status check",
                "project_id": slug,
                "model_id": "auto",
            },
        )
        assert chat_res.status_code == 200
        assert (
            _conversation_project_id(client, chat_res.json()["conversation_id"])
            == project_a["id"]
        )

        # Another owner's project is not attached to the conversation.
        gateway.requests.clear()
        chat_res = client.post(
            "/api/v1/chat/completions",
            headers=h1,
            json={
                "message": "Hello there, quick status check",
                "project_id": project_b["id"],
                "model_id": "auto",
            },
        )
        assert chat_res.status_code == 200
        assert _conversation_project_id(client, chat_res.json()["conversation_id"]) is None
        prompts = [request.system_prompt or "" for request in gateway.requests]
        assert all("Beta Chat Project" not in prompt for prompt in prompts)

        # Extraction from a turn targeting an invisible project never tags that project.
        chat_res = client.post(
            "/api/v1/chat/completions",
            headers=h1,
            json={
                "message": "I always prefer pytest for Python testing",
                "project_id": project_b["id"],
                "model_id": "auto",
            },
        )
        assert chat_res.status_code == 200
        visible_after_hidden_project = client.get(
            "/api/v1/memory", headers=h1, params={"limit": 500}
        ).json()["items"]
        assert any(
            "pytest for Python testing" in item["content"]
            for item in visible_after_hidden_project
        )
        assert all(
            item["project_id"] != project_b["id"] for item in visible_after_hidden_project
        )

        # Important inferred conversational memory becomes pending approval and emits event.
        event_bus.clear_history()
        chat_res = client.post(
            "/api/v1/chat/completions",
            headers=h1,
            json={
                "message": "I always deploy production releases on Fridays after 5pm",
                "model_id": "auto",
            },
        )
        assert chat_res.status_code == 200
        pending_items = client.get("/api/v1/memory/pending", headers=h1).json()["items"]
        matching = [item for item in pending_items if "Fridays" in item["content"]]
        assert len(matching) == 1
        pending_memory = matching[0]
        assert pending_memory["type"] == "personal"
        assert pending_memory["status"] == "pending_approval"
        assert pending_memory["approval_status"] == "pending"
        assert pending_memory["source_type"] == "conversation"
        assert pending_memory["source_id"] == chat_res.json()["conversation_id"]
        assert any(
            event["payload"]["memory_id"] == pending_memory["id"]
            for event in _memory_events("memory.pending_approval")
        )

        # Disabling auto-capture suppresses post-turn extraction.
        disabled = client.put(
            "/api/v1/memory/settings",
            headers=h1,
            json={"auto_capture_enabled": False},
        )
        assert disabled.status_code == 200
        assert disabled.json()["auto_capture_enabled"] is False
        event_bus.clear_history()
        pending_before = len(
            client.get("/api/v1/memory/pending", headers=h1).json()["items"]
        )
        chat_res = client.post(
            "/api/v1/chat/completions",
            headers=h1,
            json={
                "message": "I never use spaces for indentation",
                "model_id": "auto",
            },
        )
        assert chat_res.status_code == 200
        pending_after = len(
            client.get("/api/v1/memory/pending", headers=h1).json()["items"]
        )
        assert pending_after == pending_before
        assert not _memory_events("memory.pending_approval")
        all_items = client.get(
            "/api/v1/memory", headers=h1, params={"limit": 500}
        ).json()["items"]
        assert all("never use spaces" not in item["content"] for item in all_items)


def test_project_and_task_memory_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    with _phase7_client() as (client, _gateway, tok1, tok2, _owner_id, _other_id):
        h1 = {"Authorization": f"Bearer {tok1}"}
        h2 = {"Authorization": f"Bearer {tok2}"}
        _ = h2

        project_res = client.post(
            "/api/v1/projects", headers=h1, json={"name": "Hook Project"}
        )
        assert project_res.status_code == 201
        project_id = project_res.json()["id"]
        assert (
            client.get(
                "/api/v1/memory",
                headers=h1,
                params={"project_id": project_id, "limit": 500},
            ).json()["items"]
            == []
        )

        task_res = client.post(
            f"/api/v1/projects/{project_id}/tasks",
            headers=h1,
            json={
                "title": "Implement memory hooks",
                "description": "Wire task outcome ingestion",
                "status": "in_progress",
            },
        )
        assert task_res.status_code == 201
        task_id = task_res.json()["id"]
        assert (
            client.get(
                "/api/v1/memory",
                headers=h1,
                params={"project_id": project_id, "limit": 500},
            ).json()["items"]
            == []
        )

        event_bus.clear_history()
        update_res = client.patch(
            f"/api/v1/projects/tasks/{task_id}",
            headers=h1,
            json={
                "status": "completed",
                "output_payload": {
                    "verified": True,
                    "tests_passed": True,
                    "verification_evidence": "pytest suite green",
                    "steps": ["Run pytest", "Apply database migration"],
                    "files_changed": ["apps/api/services/projects.py"],
                    "summary": "Memory hooks implemented",
                },
            },
        )
        assert update_res.status_code == 200
        items = client.get(
            "/api/v1/memory",
            headers=h1,
            params={"project_id": project_id, "limit": 500},
        ).json()["items"]
        assert any(
            "Task 'Implement memory hooks' completed" in item["content"]
            and item["status"] == "active"
            and item["structured_data"].get("project_memory_kind")
            == "development_progress"
            for item in items
        )
        assert any(
            item["type"] == "procedural"
            and "Apply database migration" in item["content"]
            and "verified" in item["tags"]
            and item["status"] == "active"
            for item in items
        )
        assert any(
            "apps/api/services/projects.py" in item["content"]
            and item["status"] == "pending_approval"
            for item in items
        )
        assert _memory_events("memory.pending_approval")

        failed_task = client.post(
            f"/api/v1/projects/{project_id}/tasks",
            headers=h1,
            json={
                "title": "Run database migration",
                "description": "Migrate production schema",
                "status": "in_progress",
            },
        ).json()
        fail_res = client.patch(
            f"/api/v1/projects/tasks/{failed_task['id']}",
            headers=h1,
            json={
                "status": "failed",
                "output_payload": {"error": "Database migration lock timeout"},
            },
        )
        assert fail_res.status_code == 200
        items = client.get(
            "/api/v1/memory",
            headers=h1,
            params={"project_id": project_id, "limit": 500},
        ).json()["items"]
        error_items = [
            item for item in items if "Database migration lock timeout" in item["content"]
        ]
        assert error_items
        assert any(
            item["structured_data"].get("project_memory_kind") == "previous_error"
            for item in error_items
        )

        # Updating a project best-effort syncs an existing knowledge snapshot.
        snapshot_calls: list[str] = []

        def _fake_snapshot(target_project_id: str) -> dict[str, Any]:
            snapshot_calls.append(str(target_project_id))
            return {
                "design_decisions": ["Use Redis Streams for orchestration events"],
                "tech_stack": ["FastAPI", "PostgreSQL"],
            }

        monkeypatch.setattr(
            memory_service, "_load_project_knowledge_snapshot", _fake_snapshot
        )
        project_update = client.put(
            f"/api/v1/projects/{project_id}",
            headers=h1,
            json={"description": "Updated project description"},
        )
        assert project_update.status_code == 200
        assert snapshot_calls
        items = client.get(
            "/api/v1/memory",
            headers=h1,
            params={"project_id": project_id, "limit": 500},
        ).json()["items"]
        assert any(
            "Redis Streams for orchestration events" in item["content"]
            and item["type"] == "project"
            and item["source_type"] == "project"
            and item["status"] == "active"
            for item in items
        )


def test_orchestration_memory_context_and_task_outcome_ingestion() -> None:
    with _phase7_client() as (client, _gateway, tok1, _tok2, owner_id, _other_id):
        h1 = {"Authorization": f"Bearer {tok1}"}
        project_res = client.post(
            "/api/v1/projects", headers=h1, json={"name": "Orchestration Memory Project"}
        )
        project_id = project_res.json()["id"]

        personal_mem = client.post(
            "/api/v1/memory",
            headers=h1,
            json={
                "content": "Always run Ruff and mypy for Python code quality checks",
                "type": "personal",
                "importance": 0.8,
            },
        )
        assert personal_mem.status_code == 201
        project_mem = client.post(
            "/api/v1/memory",
            headers=h1,
            json={
                "content": "Project architecture uses LangGraph orchestrator with PostgreSQL checkpointer",
                "type": "project",
                "project_id": project_id,
                "scope": "project",
            },
        )
        assert project_mem.status_code == 201

        async def _exercise() -> dict[str, Any]:
            async with db_manager.session() as s:
                user = await s.get(User, uuid.UUID(owner_id))
                assert user is not None
                provider = _build_db_context_provider(s, user)
                context = await provider(
                    "How should I configure Ruff and mypy for the LangGraph orchestrator service?",
                    None,
                    project_id,
                    owner_id,
                )
                state = NexusState(
                    request_id="req-orch-memory",
                    thread_id="thr-orch-memory",
                    project_id=project_id,
                    user_request="Implement orchestration memory hooks",
                    completed_tasks=[
                        {
                            "task_id": "task-orch-1",
                            "title": "Implement orchestration memory hooks",
                            "status": "completed",
                            "verified": True,
                            "tests_passed": True,
                            "verification_evidence": "pytest integration suite green",
                            "steps": ["Write integration tests", "Run pytest"],
                            "files_changed": [
                                "apps/api/services/orchestration.py"
                            ],
                        }
                    ],
                    failed_tasks=[
                        {
                            "task_id": "task-orch-2",
                            "title": "Retry failed migration",
                            "status": "failed",
                            "error": "Migration lock timeout",
                        }
                    ],
                )
                await _ingest_orchestration_task_memories(s, user, state)
                await s.commit()
                return context

        context = client.portal.call(_exercise)  # type: ignore[union-attr]
        contents = [item["content"] for item in context["memories"]]
        assert any("Ruff and mypy" in content for content in contents)
        assert any("LangGraph orchestrator" in content for content in contents)
        # Context retrieval must not record access logs.
        personal_detail = client.get(
            f"/api/v1/memory/{personal_mem.json()['id']}", headers=h1
        ).json()
        assert personal_detail["access_count"] == 0
        assert personal_detail["access_logs"] == []

        items = client.get(
            "/api/v1/memory",
            headers=h1,
            params={"project_id": project_id, "limit": 500},
        ).json()["items"]
        assert any(
            "Task 'Implement orchestration memory hooks' completed" in item["content"]
            and item["status"] == "active"
            for item in items
        )
        assert any(
            item["type"] == "procedural"
            and "Write integration tests" in item["content"]
            and item["status"] == "active"
            for item in items
        )
        assert any(
            "Migration lock timeout" in item["content"]
            and item["structured_data"].get("project_memory_kind")
            == "previous_error"
            for item in items
        )

        # API orchestration run works with the memory context provider wired in.
        run_res = client.post(
            "/api/v1/orchestration/runs",
            headers=h1,
            json={
                "user_request": "Explain how Kubernetes works.",
                "source": "chat",
                "project_id": project_id,
            },
        )
        assert run_res.status_code == 200
        assert run_res.json()["status"] == "completed"
