"""Comprehensive tests for Nexus OS Phase 1 Auth, DB-backed APIs, SSE & WebSockets."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from typing import ClassVar

import httpx
import pytest
import pytest_asyncio
from auth.security import hash_password, verify_password
from config import settings
from database import db_manager
from database.models import AuditLog, User, utc_now
from database.models import Session as SessionModel
from fastapi.testclient import TestClient
from main import app
from services.events import event_bus
from services.models import model_service
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect

from packages.provider_adapters import ModelRequest, ModelResponse


class _FastStubGateway:
    """Fast deterministic gateway stub so auth/CRUD/WS tests never wait on closed ports."""

    model_aliases: ClassVar[dict[str, str]] = {}

    async def generate(self, request: ModelRequest) -> ModelResponse:
        prompt = request.prompt or ""
        if not prompt and request.messages:
            prompt = request.messages[-1].content
        return ModelResponse(
            model=request.model if request.model != "auto" else "claude-sonnet-4",
            provider="stub",
            content=f"Nexus OS ({request.model}) processed: {prompt}",
            prompt_tokens=max(1, len(prompt.split())),
            completion_tokens=6,
            total_tokens=max(1, len(prompt.split())) + 6,
            cost_usd=0.0,
            latency_ms=1.0,
        )


@pytest_asyncio.fixture()
async def isolated_db(tmp_path: Path) -> AsyncIterator[Path]:
    """Point the shared db_manager at an isolated temporary SQLite async DB."""
    db_file = tmp_path / "test_nexus_api.db"
    original_url = db_manager.database_url
    original_gateway = model_service.gateway
    await model_service.stop_health_loop()
    await db_manager.shutdown()
    db_manager.database_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    await db_manager.startup()
    await db_manager.create_all_tables()
    model_service.reset_runtime_state()
    model_service.gateway = _FastStubGateway()  # type: ignore[assignment]
    event_bus.clear_history()
    try:
        yield db_file
    finally:
        model_service.gateway = original_gateway
        model_service.reset_runtime_state()
        await model_service.stop_health_loop()
        await db_manager.shutdown()
        db_manager.database_url = original_url
        event_bus.clear_history()


@pytest.fixture()
def sync_test_client(tmp_path: Path):
    """Synchronous TestClient with isolated SQLite DB for WebSocket & lifespan tests."""
    import asyncio

    db_file = tmp_path / "test_nexus_ws.db"
    original_url = db_manager.database_url
    original_gateway = model_service.gateway

    async def _prep() -> None:
        await model_service.stop_health_loop()
        await db_manager.shutdown()
        db_manager.database_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
        await db_manager.startup()
        await db_manager.create_all_tables()

    async def _cleanup() -> None:
        await model_service.stop_health_loop()
        await db_manager.shutdown()
        db_manager.database_url = original_url

    asyncio.run(_prep())
    model_service.reset_runtime_state()
    model_service.gateway = _FastStubGateway()  # type: ignore[assignment]
    event_bus.clear_history()
    try:
        with TestClient(app) as client:
            yield client
    finally:
        model_service.gateway = original_gateway
        model_service.reset_runtime_state()
        asyncio.run(_cleanup())
        event_bus.clear_history()


def test_argon2id_hashing_and_verification() -> None:
    secret = "S3cure-Nexus-Pass!"
    hashed = hash_password(secret)
    assert hashed.startswith("$argon2id$")
    assert verify_password(secret, hashed) is True
    assert verify_password("wrong-password", hashed) is False
    assert verify_password("", hashed) is False
    assert verify_password(secret, "not-a-valid-hash") is False


@pytest.mark.asyncio
async def test_auth_login_cookie_me_logout_and_audit(isolated_db: Path) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Unauthenticated requests must be rejected with 401
        unauth_me = await client.get("/api/v1/auth/me")
        assert unauth_me.status_code == 401

        unauth_projects = await client.get("/api/v1/projects")
        assert unauth_projects.status_code == 401

        # Public /health remains accessible
        health = await client.get("/health")
        assert health.status_code == 200
        assert health.json()["database"] == "healthy"

        # Invalid login returns 401 and writes deny audit log
        bad_login = await client.post(
            "/api/v1/auth/login",
            json={"email": settings.NEXUS_ADMIN_EMAIL, "password": "wrong-password"},
        )
        assert bad_login.status_code == 401

        # Valid login sets HTTP-only cookie and creates persistent session row
        login_res = await client.post(
            "/api/v1/auth/login",
            json={
                "email": settings.NEXUS_ADMIN_EMAIL,
                "password": settings.NEXUS_ADMIN_PASSWORD,
            },
        )
        assert login_res.status_code == 200
        login_data = login_res.json()
        assert login_data["authenticated"] is True
        assert login_data["user"]["email"] == settings.NEXUS_ADMIN_EMAIL
        assert settings.SESSION_COOKIE_NAME in login_res.cookies

        set_cookie_header = login_res.headers.get("set-cookie", "").lower()
        assert "httponly" in set_cookie_header
        assert "samesite=lax" in set_cookie_header

        # Authenticated /me returns active user & session
        me_res = await client.get("/api/v1/auth/me")
        assert me_res.status_code == 200
        me_data = me_res.json()
        assert me_data["authenticated"] is True
        assert me_data["user"]["email"] == settings.NEXUS_ADMIN_EMAIL

        # Verify session and Argon2id password hash in DB
        async with db_manager.session() as db:
            user = (
                await db.execute(select(User).where(User.email == settings.NEXUS_ADMIN_EMAIL))
            ).scalar_one()
            assert user.password_hash.startswith("$argon2id$")
            sessions = (
                await db.execute(select(SessionModel).where(SessionModel.user_id == user.id))
            ).scalars().all()
            assert len(sessions) == 1
            assert sessions[0].status == "active"

            audits = (await db.execute(select(AuditLog))).scalars().all()
            actions = {(a.action, a.decision) for a in audits}
            assert ("auth.login", "deny") in actions
            assert ("auth.login", "allow") in actions

        # Logout revokes session and clears cookie
        logout_res = await client.post("/api/v1/auth/logout")
        assert logout_res.status_code == 200
        assert logout_res.json()["logged_out"] is True

        post_logout_me = await client.get("/api/v1/auth/me")
        assert post_logout_me.status_code == 401


@pytest.mark.asyncio
async def test_expired_session_is_rejected(isolated_db: Path) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        login_res = await client.post(
            "/api/v1/auth/login",
            json={
                "email": settings.NEXUS_ADMIN_EMAIL,
                "password": settings.NEXUS_ADMIN_PASSWORD,
            },
        )
        assert login_res.status_code == 200

        async with db_manager.session() as db:
            session_row = (await db.execute(select(SessionModel))).scalar_one()
            session_row.expires_at = utc_now() - timedelta(minutes=5)

        me_res = await client.get("/api/v1/auth/me")
        assert me_res.status_code == 401


@pytest.mark.asyncio
async def test_db_backed_crud_and_events_emitted(isolated_db: Path) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        login_res = await client.post(
            "/api/v1/auth/login",
            json={
                "email": settings.NEXUS_ADMIN_EMAIL,
                "password": settings.NEXUS_ADMIN_PASSWORD,
            },
        )
        assert login_res.status_code == 200

        # Projects & Tasks CRUD
        proj_res = await client.post(
            "/api/v1/projects",
            json={"name": "Nexus Core", "description": "Phase 1 foundation"},
        )
        assert proj_res.status_code == 201
        project_id = proj_res.json()["id"]

        projects_list = await client.get("/api/v1/projects")
        assert projects_list.status_code == 200
        assert any(p["id"] == project_id for p in projects_list.json())

        task_res = await client.post(
            f"/api/v1/projects/{project_id}/tasks",
            json={"title": "Wire Auth", "assigned_agent_id": "coder"},
        )
        assert task_res.status_code == 201
        task_id = task_res.json()["id"]

        task_upd = await client.put(
            f"/api/v1/projects/tasks/{task_id}",
            json={"status": "completed"},
        )
        assert task_upd.status_code == 200
        assert task_upd.json()["status"] == "completed"

        # Chat completion & conversation persistence
        chat_res = await client.post(
            "/api/v1/chat/completions",
            json={"message": "Summarize Phase 1 status", "model_id": "claude-sonnet-4"},
        )
        assert chat_res.status_code == 200
        conv_id = chat_res.json()["conversation_id"]

        conv_detail = await client.get(f"/api/v1/chat/conversations/{conv_id}")
        assert conv_detail.status_code == 200
        assert len(conv_detail.json()["messages"]) == 2

        # Agents & Executions
        agents_res = await client.get("/api/v1/agents")
        assert agents_res.status_code == 200
        assert any(a["slug"] == "coder" for a in agents_res.json())

        exec_res = await client.post(
            "/api/v1/agents/coder/execute",
            json={"task_id": task_id, "prompt": "Run checks"},
        )
        assert exec_res.status_code == 200
        assert exec_res.json()["agent_id"] == "coder"

        # Approvals
        appr_res = await client.post(
            "/api/v1/approvals",
            json={"action": "workspace:write", "resource": "apps/api/main.py", "task_id": task_id},
        )
        assert appr_res.status_code == 201
        approval_id = appr_res.json()["id"]

        decide_res = await client.post(
            f"/api/v1/approvals/{approval_id}/decide",
            json={"decision": "approved", "reason": "Verified diff"},
        )
        assert decide_res.status_code == 200
        assert decide_res.json()["status"] == "approved"

        # Memory, Settings & Dashboards
        mem_res = await client.post("/api/v1/memory", json={"content": "Argon2id auth active", "type": "semantic"})
        assert mem_res.status_code == 201
        mem_search = await client.post("/api/v1/memory/search", json={"query": "Argon2id"})
        assert mem_search.status_code == 200
        assert len(mem_search.json()["results"]) == 1

        upd_settings = await client.put("/api/v1/settings", json={"temperature": 0.3})
        assert upd_settings.status_code == 200
        assert upd_settings.json()["temperature"] == 0.3

        metrics = await client.get("/api/v1/dashboards/metrics/summary")
        assert metrics.status_code == 200
        m_data = metrics.json()
        assert m_data["total_projects"] >= 1
        assert m_data["total_tasks"] >= 1
        assert m_data["total_conversations"] >= 1
        assert m_data["memory_count"] >= 1

        # Verify standard SSE event payload structure via /api/v1/events/stream?once=true
        async with client.stream("GET", "/api/v1/events/stream?once=true") as sse_res:
            assert sse_res.status_code == 200
            assert "text/event-stream" in sse_res.headers["content-type"]
            body = (await sse_res.aread()).decode("utf-8")

        parsed_events = []
        for block in body.strip().split("\n\n"):
            data_lines = [line[6:] for line in block.splitlines() if line.startswith("data: ")]
            if data_lines:
                parsed_events.append(json.loads("\n".join(data_lines)))

        assert len(parsed_events) >= 2
        event_types = {e["event_type"] for e in parsed_events}
        assert "system.connected" in event_types
        assert "task.created" in event_types
        assert "agent.started" in event_types
        assert "approval.decided" in event_types

        sample = next(e for e in parsed_events if e["event_type"] == "agent.started")
        assert set(sample.keys()) == {
            "event_id",
            "event_type",
            "task_id",
            "agent_id",
            "timestamp",
            "payload",
        }
        assert sample["task_id"] == task_id
        assert sample["agent_id"] == "coder"
        assert sample["timestamp"].endswith("Z")


def test_websocket_auth_and_messaging(sync_test_client: TestClient) -> None:
    # Unauthenticated WebSocket connections must be rejected
    with pytest.raises(WebSocketDisconnect), sync_test_client.websocket_connect("/api/v1/events/ws") as ws:
        ws.receive_json()

    with pytest.raises(WebSocketDisconnect), sync_test_client.websocket_connect("/api/v1/chat/ws") as ws:
        ws.receive_json()

    # Authenticate via HTTP login to acquire session cookie
    login = sync_test_client.post(
        "/api/v1/auth/login",
        json={
            "email": settings.NEXUS_ADMIN_EMAIL,
            "password": settings.NEXUS_ADMIN_PASSWORD,
        },
    )
    assert login.status_code == 200

    # Events WebSocket: connect, ping/pong, publish event
    with sync_test_client.websocket_connect("/api/v1/events/ws") as ws:
        connected = ws.receive_json()
        assert connected["event_type"] == "system.connected"
        assert set(connected.keys()) == {
            "event_id",
            "event_type",
            "task_id",
            "agent_id",
            "timestamp",
            "payload",
        }

        ws.send_json({"type": "ping"})
        pong = ws.receive_json()
        assert pong["event_type"] == "system.pong"

    # Chat WebSocket: send message, persist in DB, receive chat events
    with sync_test_client.websocket_connect("/api/v1/chat/ws") as ws:
        connected = ws.receive_json()
        assert connected["event_type"] == "system.connected"

        ws.send_json({"message": "Hello via WS", "model_id": "claude-sonnet-4"})
        received_types = []
        for _ in range(6):
            msg = ws.receive_json()
            received_types.append(msg["event_type"])
            if msg["event_type"] == "chat.done":
                break
        assert "chat.message.created" in received_types
        assert "chat.token" in received_types
        assert "chat.done" in received_types

    convs = sync_test_client.get("/api/v1/chat/conversations")
    assert convs.status_code == 200
    assert len(convs.json()) == 1


def test_websocket_origin_allowlist(sync_test_client: TestClient) -> None:
    login = sync_test_client.post(
        "/api/v1/auth/login",
        json={
            "email": settings.NEXUS_ADMIN_EMAIL,
            "password": settings.NEXUS_ADMIN_PASSWORD,
        },
    )
    assert login.status_code == 200

    for path in ("/api/v1/events/ws", "/api/v1/chat/ws"):
        with pytest.raises(WebSocketDisconnect):
            with sync_test_client.websocket_connect(
                path,
                headers={"origin": "https://attacker.example"},
            ) as ws:
                ws.receive_json()

    with sync_test_client.websocket_connect(
        "/api/v1/events/ws",
        headers={"origin": "http://localhost:3000"},
    ) as ws:
        connected = ws.receive_json()
        assert connected["event_type"] == "system.connected"
