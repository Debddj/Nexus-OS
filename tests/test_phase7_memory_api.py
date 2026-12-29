"""Phase 7 API tests: memory CRUD, search, approval, contradictions, sync, settings."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

from auth.security import generate_session_token, hash_session_token
from config import settings
from database import db_manager
from database.models import Memory as MemoryRow, Session, User
from fastapi.testclient import TestClient
from main import app
from services.events import event_bus
from services.models import model_service

from packages.provider_adapters import ModelRequest, ModelResponse


class _FastStubGateway:
    model_aliases: ClassVar[dict[str, str]] = {}

    async def generate(self, request: ModelRequest) -> ModelResponse:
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
def _phase7_client() -> Iterator[tuple[TestClient, str, str, str, str]]:
    orig_url = db_manager.database_url
    orig_gateway = model_service.gateway
    orig_seed = settings.NEXUS_ADMIN_PASSWORD
    db_manager.database_url = "sqlite+aiosqlite:///:memory:"
    settings.NEXUS_ADMIN_PASSWORD = "AdminBootstrap!1234"
    model_service.reset_runtime_state()
    model_service.gateway = _FastStubGateway()  # type: ignore[assignment]
    event_bus.clear_history()

    tok1 = generate_session_token()
    tok2 = generate_session_token()
    try:
        with TestClient(app) as client:
            assert client.portal is not None
            # Create the schema on the TestClient event loop so the in-memory
            # StaticPool connection stays on one loop.
            client.portal.call(db_manager.create_all_tables)

            async def _seed() -> tuple[str, str]:
                async with db_manager.session() as s:
                    owner = User(
                        email="memory-owner@nexus.local",
                        username="memory_owner",
                        password_hash="argon2id$placeholder",
                        role="admin",
                    )
                    other = User(
                        email="memory-other@nexus.local",
                        username="memory_other",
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
            yield client, tok1, tok2, owner_id, other_id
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


def _insert_memory_row(
    client: TestClient,
    *,
    content: str,
    owner_id: str | None,
    memory_type: str = "semantic",
    status: str = "active",
    approval_status: str = "approved",
    source_type: str = "user",
    scope: str = "personal",
    tags: list[str] | None = None,
    importance: float = 0.5,
    confidence: float = 0.8,
) -> str:
    assert client.portal is not None
    memory_id = uuid.uuid4()

    async def _insert() -> None:
        async with db_manager.session() as s:
            s.add(
                MemoryRow(
                    id=memory_id,
                    owner_id=uuid.UUID(owner_id) if owner_id else None,
                    content=content,
                    summary=content[:160],
                    memory_type=memory_type,
                    source_type=source_type,
                    tags_json=list(tags or [memory_type]),
                    structured_data={},
                    metadata_json={},
                    importance=importance,
                    confidence=confidence,
                    approval_status=approval_status,
                    status=status,
                    scope=scope,
                    search_text=content,
                )
            )

    client.portal.call(_insert)
    return str(memory_id)


def test_memory_api_crud_search_validation_and_events() -> None:
    with _phase7_client() as (client, tok1, tok2, owner_id, other_id):
        h = {"Authorization": f"Bearer {tok1}"}
        _ = (tok2, owner_id, other_id)

        assert client.get("/api/v1/memory").status_code == 401
        assert client.get("/api/v1/memory/settings").status_code == 401
        assert client.post("/api/v1/memory/search", json={"query": "x"}).status_code == 401

        project_res = client.post(
            "/api/v1/projects", headers=h, json={"name": "Memory API Project"}
        )
        assert project_res.status_code == 201
        project_id = project_res.json()["id"]

        event_bus.clear_history()

        legacy_res = client.post(
            "/api/v1/memory",
            headers=h,
            json={"content": "Argon2id auth active", "type": "semantic"},
        )
        assert legacy_res.status_code == 201
        legacy = legacy_res.json()
        legacy_id = legacy["id"]
        uuid.UUID(legacy_id)
        assert legacy["content"] == "Argon2id auth active"
        assert legacy["type"] == legacy["memory_type"] == "semantic"
        assert legacy["status"] == "active"
        assert legacy["approval_status"] == "approved"
        assert legacy["created_at"] and legacy["updated_at"]
        created_events = _memory_events("memory.created")
        assert any(e["payload"]["memory_id"] == legacy_id for e in created_events)

        personal_res = client.post(
            "/api/v1/memory",
            headers=h,
            json={
                "content": "I prefer tabs over spaces for indentation",
                "type": "personal",
                "tags": ["preference", "editor"],
                "importance": 0.9,
                "confidence": 0.9,
            },
        )
        assert personal_res.status_code == 201
        personal = personal_res.json()
        personal_id = personal["id"]
        assert personal["type"] == "personal"
        assert "preference" in personal["tags"]
        assert personal["importance"] == 0.9

        project_memory_res = client.post(
            "/api/v1/memory",
            headers=h,
            json={
                "content": "Project architecture: API service and database schema",
                "type": "project",
                "project_id": project_id,
                "scope": "project",
                "tags": ["architecture"],
            },
        )
        assert project_memory_res.status_code == 201
        project_memory = project_memory_res.json()
        project_memory_id = project_memory["id"]
        assert project_memory["project_id"] == project_id
        assert project_memory["scope"] == "project"
        assert project_memory["structured_data"]["project_memory_kind"]

        unverified_res = client.post(
            "/api/v1/memory",
            headers=h,
            json={
                "content": "Unverified deploy workflow: run tests then deploy",
                "type": "procedural",
            },
        )
        assert unverified_res.status_code == 422
        assert "Procedural memories require" in unverified_res.json()["detail"]

        verified_res = client.post(
            "/api/v1/memory",
            headers=h,
            json={
                "content": "Verified workflow: Deploy service. Steps: 1. run tests 2. deploy",
                "type": "procedural",
                "structured_data": {
                    "tested": True,
                    "verification_evidence": "CI pipeline green",
                },
            },
        )
        assert verified_res.status_code == 201
        verified = verified_res.json()
        assert verified["type"] == "procedural"
        assert "verified" in verified["tags"]

        update_res = client.patch(
            f"/api/v1/memory/{personal_id}",
            headers=h,
            json={
                "content": "I prefer tabs over spaces",
                "type": "personal",
                "tags": ["editor"],
                "importance": 0.95,
            },
        )
        assert update_res.status_code == 200
        updated = update_res.json()
        assert updated["content"] == "I prefer tabs over spaces"
        assert updated["tags"] == ["editor"]
        assert updated["importance"] == 0.95
        assert _memory_events("memory.updated")

        procedural_patch = client.patch(
            f"/api/v1/memory/{personal_id}",
            headers=h,
            json={"type": "procedural"},
        )
        assert procedural_patch.status_code == 422
        missing_patch = client.patch(
            f"/api/v1/memory/{uuid.uuid4()}",
            headers=h,
            json={"content": "nope"},
        )
        assert missing_patch.status_code == 404

        filtered = client.get(
            "/api/v1/memory",
            headers=h,
            params={"type": "project", "project_id": project_id},
        )
        assert filtered.status_code == 200
        filtered_data = filtered.json()
        assert filtered_data["count"] == 1
        assert filtered_data["items"][0]["id"] == project_memory_id

        personal_list = client.get("/api/v1/memory?type=personal", headers=h)
        assert personal_list.status_code == 200
        personal_items = personal_list.json()["items"]
        assert [item["id"] for item in personal_items if item["id"] == personal_id]

        detail = client.get(f"/api/v1/memory/{personal_id}", headers=h)
        assert detail.status_code == 200
        detail_data = detail.json()
        assert [source["source_type"] for source in detail_data["sources"]] == ["user"]
        assert detail_data["relationships"] == []
        assert detail_data["access_logs"] == []

        sources = client.get(f"/api/v1/memory/{personal_id}/sources", headers=h)
        assert sources.status_code == 200
        assert len(sources.json()) == 1
        assert sources.json()[0]["memory_id"] == personal_id

        relationships = client.get(f"/api/v1/memory/{personal_id}/relationships", headers=h)
        assert relationships.status_code == 200
        assert relationships.json() == []

        search_res = client.post(
            "/api/v1/memory/search",
            headers=h,
            json={"query": "Argon2id", "record_access": True},
        )
        assert search_res.status_code == 200
        search_data = search_res.json()
        assert search_data["query"] == "Argon2id"
        assert search_data["count"] == len(search_data["results"]) >= 1
        top = search_data["results"][0]
        assert top["id"] == legacy_id
        assert top["score"] > 0
        assert top["semantic_score"] >= 0
        assert top["keyword_score"] >= 0
        assert top["reason"]
        assert "sources_count" in top

        logs = client.get(f"/api/v1/memory/{legacy_id}/access-logs", headers=h)
        assert logs.status_code == 200
        logs_data = logs.json()
        assert logs_data
        assert any(item["query"] == "Argon2id" for item in logs_data)
        assert logs_data[0]["access_type"] == "retrieve"

        after_access = client.get(f"/api/v1/memory/{legacy_id}", headers=h).json()
        assert after_access["access_count"] == len(logs_data)

        no_access = client.post(
            "/api/v1/memory/search",
            headers=h,
            json={"query": "Argon2id", "record_access": False},
        )
        assert no_access.status_code == 200
        unchanged = client.get(f"/api/v1/memory/{legacy_id}", headers=h).json()
        assert unchanged["access_count"] == after_access["access_count"]

        graph = client.get("/api/v1/memory/graph", headers=h)
        assert graph.status_code == 200
        graph_data = graph.json()
        node_ids = {node["id"] for node in graph_data["nodes"]}
        assert {legacy_id, personal_id, project_memory_id} <= node_ids
        assert isinstance(graph_data["edges"], list)

        exported = client.get(
            "/api/v1/memory/export", headers=h, params={"include_access_logs": True}
        )
        assert exported.status_code == 200
        exported_data = exported.json()
        assert exported_data["version"] == 1
        assert exported_data["owner_id"] == str(owner_id)
        assert exported_data["count"] == len(exported_data["memories"])
        assert set(exported_data["settings"]) >= {"auto_capture_enabled", "consolidation_enabled"}
        exported_by_id = {item["id"]: item for item in exported_data["memories"]}
        assert legacy_id in exported_by_id
        assert "sources" in exported_by_id[legacy_id]
        assert "relationships" in exported_by_id[legacy_id]
        assert "access_logs" in exported_by_id[legacy_id]

        temp_res = client.post(
            "/api/v1/memory",
            headers=h,
            json={"content": "Temporary memory to delete", "type": "semantic"},
        )
        assert temp_res.status_code == 201
        temp_id = temp_res.json()["id"]
        delete_res = client.delete(f"/api/v1/memory/{temp_id}", headers=h)
        assert delete_res.status_code == 200
        assert delete_res.json() == {"deleted": True, "id": temp_id}
        assert client.get(f"/api/v1/memory/{temp_id}", headers=h).status_code == 404
        assert any(
            e["payload"]["memory_id"] == temp_id for e in _memory_events("memory.deleted")
        )


def test_memory_api_approval_contradictions_sync_settings_and_isolation() -> None:
    with _phase7_client() as (client, tok1, tok2, owner_id, other_id):
        h1 = {"Authorization": f"Bearer {tok1}"}
        h2 = {"Authorization": f"Bearer {tok2}"}

        project_res = client.post(
            "/api/v1/projects", headers=h1, json={"name": "Memory Sync Project"}
        )
        assert project_res.status_code == 201
        project_id = project_res.json()["id"]

        pending_id = _insert_memory_row(
            client,
            content="I always deploy on Fridays after lunch",
            owner_id=owner_id,
            memory_type="personal",
            status="pending_approval",
            approval_status="pending",
            source_type="conversation",
            importance=0.9,
            confidence=0.9,
        )
        pending_list = client.get("/api/v1/memory/pending", headers=h1)
        assert pending_list.status_code == 200
        assert pending_id in [item["id"] for item in pending_list.json()["items"]]

        approve_res = client.post(f"/api/v1/memory/{pending_id}/approve", headers=h1)
        assert approve_res.status_code == 200
        approved = approve_res.json()
        assert approved["status"] == "active"
        assert approved["approval_status"] == "approved"
        assert any(
            e["payload"]["memory_id"] == pending_id for e in _memory_events("memory.approved")
        )
        assert pending_id not in [
            item["id"] for item in client.get("/api/v1/memory/pending", headers=h1).json()["items"]
        ]

        reject_id = _insert_memory_row(
            client,
            content="I usually review pull requests in the morning",
            owner_id=owner_id,
            memory_type="personal",
            status="pending_approval",
            approval_status="pending",
            source_type="conversation",
            importance=0.85,
            confidence=0.9,
        )
        reject_res = client.post(f"/api/v1/memory/{reject_id}/reject", headers=h1)
        assert reject_res.status_code == 200
        rejected = reject_res.json()
        assert rejected["status"] == "rejected"
        assert rejected["approval_status"] == "rejected"
        assert any(
            e["payload"]["memory_id"] == reject_id for e in _memory_events("memory.rejected")
        )
        assert client.post(f"/api/v1/memory/{uuid.uuid4()}/approve", headers=h1).status_code == 404
        assert client.post(f"/api/v1/memory/{uuid.uuid4()}/reject", headers=h1).status_code == 404

        pref_a = client.post(
            "/api/v1/memory",
            headers=h1,
            json={
                "content": "I prefer tabs over spaces for indentation",
                "type": "personal",
                "importance": 0.9,
                "confidence": 0.9,
            },
        )
        assert pref_a.status_code == 201
        pref_b = client.post(
            "/api/v1/memory",
            headers=h1,
            json={
                "content": "I prefer spaces over tabs for indentation",
                "type": "personal",
                "importance": 0.9,
                "confidence": 0.9,
            },
        )
        assert pref_b.status_code == 201
        pref_a_id = pref_a.json()["id"]
        pref_b_id = pref_b.json()["id"]

        contradictions = client.get("/api/v1/memory/contradictions", headers=h1)
        assert contradictions.status_code == 200
        contradiction_items = contradictions.json()["items"]
        item = next(
            entry
            for entry in contradiction_items
            if {entry["source_memory_id"], entry["target_memory_id"]}
            == {pref_a_id, pref_b_id}
        )
        relationship_id = item["relationship_id"]
        assert item["requires_user_resolution"] is True

        invalid_resolution = client.post(
            f"/api/v1/memory/contradictions/{relationship_id}/resolve",
            headers=h1,
            json={"resolution": "not-a-resolution"},
        )
        assert invalid_resolution.status_code == 422
        unknown_resolution = client.post(
            f"/api/v1/memory/contradictions/{uuid.uuid4()}/resolve",
            headers=h1,
            json={"resolution": "keep_source"},
        )
        assert unknown_resolution.status_code == 404

        resolved = client.post(
            f"/api/v1/memory/contradictions/{relationship_id}/resolve",
            headers=h1,
            json={"resolution": "keep_source"},
        )
        assert resolved.status_code == 200
        resolved_data = resolved.json()
        assert resolved_data["relationship"]["status"] == "resolved"
        assert resolved_data["chosen_memory_id"] == item["source_memory_id"]
        assert resolved_data["outdated_memory_id"] == item["target_memory_id"]
        assert _memory_events("memory.contradiction.resolved")
        outdated = client.get(
            f"/api/v1/memory/{resolved_data['outdated_memory_id']}", headers=h1
        )
        assert outdated.status_code == 200
        assert outdated.json()["status"] == "outdated"
        assert outdated.json()["metadata"]["superseded_by"] == resolved_data["chosen_memory_id"]
        remaining_contradictions = client.get("/api/v1/memory/contradictions", headers=h1).json()
        assert all(
            entry["relationship_id"] != relationship_id
            for entry in remaining_contradictions["items"]
        )

        preview = client.post(
            "/api/v1/memory/consolidate", headers=h1, json={"apply": False}
        )
        assert preview.status_code == 200
        preview_data = preview.json()
        assert preview_data["applied"] is False
        assert set(preview_data) >= {
            "applied",
            "duplicates_found",
            "merged_ids",
            "contradictions",
            "relationships_created",
            "outdated_ids",
            "requires_user_resolution",
            "summary",
        }
        assert all(
            {entry["source_memory_id"], entry["target_memory_id"]} != {pref_a_id, pref_b_id}
            for entry in preview_data["contradictions"]
        )

        default_settings = client.get("/api/v1/memory/settings", headers=h1)
        assert default_settings.status_code == 200
        defaults = default_settings.json()
        assert defaults["auto_capture_enabled"] is True
        assert defaults["approval_required"] is True
        assert defaults["approval_importance_threshold"] == 0.6
        assert set(defaults["auto_capture_types"]) == {
            "personal",
            "episodic",
            "semantic",
            "procedural",
            "project",
        }

        updated_settings = client.put(
            "/api/v1/memory/settings",
            headers=h1,
            json={
                "auto_capture_enabled": False,
                "approval_importance_threshold": 0.75,
                "auto_capture_types": ["personal", "semantic", "project"],
                "consolidation_enabled": False,
                "max_memories_per_extraction": 8,
            },
        )
        assert updated_settings.status_code == 200
        updated_data = updated_settings.json()
        assert updated_data["auto_capture_enabled"] is False
        assert updated_data["approval_importance_threshold"] == 0.75
        assert updated_data["auto_capture_types"] == ["personal", "semantic", "project"]
        assert updated_data["consolidation_enabled"] is False
        assert updated_data["max_memories_per_extraction"] == 8
        assert client.get("/api/v1/memory/settings", headers=h1).json() == updated_data

        reenabled = client.put(
            "/api/v1/memory/settings",
            headers=h1,
            json={"auto_capture_enabled": True},
        )
        assert reenabled.status_code == 200
        reenabled_data = reenabled.json()
        assert reenabled_data["auto_capture_enabled"] is True
        assert reenabled_data["approval_importance_threshold"] == 0.75
        assert reenabled_data["consolidation_enabled"] is False
        assert reenabled_data["max_memories_per_extraction"] == 8

        other_settings = client.get("/api/v1/memory/settings", headers=h2)
        assert other_settings.status_code == 200
        assert other_settings.json()["auto_capture_enabled"] is True
        assert other_settings.json()["consolidation_enabled"] is True

        global_id = _insert_memory_row(
            client,
            content="Global maintenance window on Sundays",
            owner_id=None,
            memory_type="semantic",
            tags=["global"],
        )
        global_detail = client.get(f"/api/v1/memory/{global_id}", headers=h1)
        assert global_detail.status_code == 200
        assert global_detail.json()["owner_id"] is None
        assert client.patch(
            f"/api/v1/memory/{global_id}", headers=h1, json={"content": "hacked"}
        ).status_code == 404
        assert client.delete(f"/api/v1/memory/{global_id}", headers=h1).status_code == 404
        assert client.get(f"/api/v1/memory/{global_id}", headers=h2).status_code == 200

        other_list = client.get("/api/v1/memory", headers=h2)
        assert other_list.status_code == 200
        other_items = other_list.json()["items"]
        assert {item["id"] for item in other_items} == {global_id}
        assert client.get(f"/api/v1/memory/{pref_a_id}", headers=h2).status_code == 404
        assert client.patch(
            f"/api/v1/memory/{pref_a_id}", headers=h2, json={"content": "hacked"}
        ).status_code == 404
        assert client.delete(f"/api/v1/memory/{pref_a_id}", headers=h2).status_code == 404
        other_search = client.post(
            "/api/v1/memory/search", headers=h2, json={"query": "Argon2id"}
        )
        assert other_search.status_code == 200
        assert other_search.json()["results"] == []
        other_export = client.get("/api/v1/memory/export", headers=h2)
        assert other_export.status_code == 200
        assert [item["id"] for item in other_export.json()["memories"]] == [global_id]

        sync_res = client.post(
            f"/api/v1/memory/projects/{project_id}/sync",
            headers=h1,
            json={
                "knowledge": {
                    "design_decisions": ["Use PostgreSQL with pgvector for memory search"],
                    "tech_stack": ["FastAPI", "PostgreSQL"],
                    "important_files": ["apps/api/services/memory.py"],
                }
            },
        )
        assert sync_res.status_code == 200
        sync_data = sync_res.json()
        assert len(sync_data["created"]) == 3
        assert sync_data["pending"] == []
        for created in sync_data["created"]:
            assert created["project_id"] == project_id
            assert created["scope"] == "project"
            assert created["type"] == "project"
            assert created["source_type"] == "project"
            assert created["status"] == "active"
        assert any(
            e["payload"].get("project_id") == project_id for e in _memory_events("memory.created")
        )

        duplicate_sync = client.post(
            f"/api/v1/memory/projects/{project_id}/sync",
            headers=h1,
            json={
                "knowledge": {
                    "design_decisions": ["Use PostgreSQL with pgvector for memory search"],
                    "tech_stack": ["FastAPI", "PostgreSQL"],
                    "important_files": ["apps/api/services/memory.py"],
                }
            },
        )
        assert duplicate_sync.status_code == 200
        assert duplicate_sync.json()["created"] == []
        assert len(duplicate_sync.json()["duplicates"]) == 3

        assert client.post(
            f"/api/v1/memory/projects/{project_id}/sync", headers=h2, json={}
        ).status_code == 404
        assert client.post(
            f"/api/v1/memory/projects/{uuid.uuid4()}/sync", headers=h1, json={}
        ).status_code == 404
        assert client.post(
            f"/api/v1/memory/projects/{project_id}/sync", headers=h1
        ).status_code == 404

        owner_list = client.get(
            "/api/v1/memory", headers=h1, params={"limit": 500}
        )
        assert owner_list.status_code == 200
        owner_count = owner_list.json()["count"]
        metrics = client.get("/api/v1/dashboards/metrics/summary", headers=h1)
        assert metrics.status_code == 200
        assert metrics.json()["memory_count"] >= owner_count
