"""Phase 3 API tests: Tool Registry, Permissions, Approvals, Redaction, and Terminal WS."""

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
    AuditLog,
    Base,
    PermissionPolicy,
    Session,
    ToolExecution,
    User,
)
from fastapi.testclient import TestClient
from main import app
from services.events import event_bus
from services.models import model_service
from services.terminal_sessions import terminal_session_manager
from services.tools import tool_service
from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session as SyncSession
from starlette.websockets import WebSocketDisconnect

from packages.sandbox import RootlessStatus, SandboxConfig, SandboxError, SandboxManager
from packages.sandbox.runtime import ExecOutput
from packages.tools import ALL_TOOL_IDS, FakeBrowserBackend, redact_secrets


class _FakeInteractiveTransport:
    """In-memory InteractiveTransport for deterministic WS terminal streaming tests."""

    def __init__(self, *, exit_code: int = 0) -> None:
        self.written: list[bytes] = []
        self.stdout_chunks: asyncio.Queue[bytes] = asyncio.Queue()
        self.stderr_chunks: asyncio.Queue[bytes] = asyncio.Queue()
        self.resized_to: list[tuple[int, int]] = []
        self.signals: list[str] = []
        self.terminated: list[bool] = []
        self.closed = False
        self._exit_code = exit_code
        self._done = asyncio.Event()

    async def write(self, data: bytes) -> None:
        self.written.append(data)
        text = data.decode("utf-8", errors="replace")
        if text.strip() == "exit":
            self.finish()
        else:
            await self.stdout_chunks.put(f"echo:{text}".encode())

    async def read_stdout(self, n: int = 4096) -> bytes:
        return await self.stdout_chunks.get()

    async def read_stderr(self, n: int = 4096) -> bytes:
        return await self.stderr_chunks.get()

    async def wait(self) -> int:
        await self._done.wait()
        return self._exit_code

    async def resize(self, cols: int, rows: int) -> None:
        self.resized_to.append((cols, rows))

    async def signal(self, sig: str) -> None:
        self.signals.append(sig)

    async def terminate(self, force: bool = False) -> int:
        self.terminated.append(force)
        self.finish()
        return self._exit_code

    async def close(self) -> None:
        self.closed = True

    def finish(self) -> None:
        self.stdout_chunks.put_nowait(b"")
        self.stderr_chunks.put_nowait(b"")
        self._done.set()


class _MockContainerRuntime:
    """Mock ContainerRuntime simulating Docker without requiring a live daemon."""

    def __init__(self, *, docker_available: bool = True) -> None:
        self.status = RootlessStatus(
            rootless=False,
            effective_user="1000:1000",
            reason="Docker daemon unreachable" if not docker_available else "Mock Docker",
            docker_available=docker_available,
        )
        self.created: list[dict[str, Any]] = []
        self.removed: list[tuple[str, bool]] = []
        self.executed: list[dict[str, Any]] = []
        self.containers: dict[str, dict[str, Any]] = {}
        self.next_exec_output = ExecOutput(
            exit_code=0,
            stdout="sandbox-ok\n",
            stderr="",
            timed_out=False,
            duration_ms=7,
        )
        self.last_transport: _FakeInteractiveTransport | None = None

    async def detect_environment(self) -> RootlessStatus:
        return self.status

    async def create_container(
        self,
        *,
        session_id: str,
        manager_id: str,
        container_name: str,
        config: SandboxConfig,
        expires_at: datetime,
        rootless_status: RootlessStatus,
        restricted_network_name: str | None = None,
        egress_proxy_url: str | None = None,
    ) -> str:
        cid = f"cid-{session_id}"
        record = {
            "id": cid,
            "name": container_name,
            "state": "running",
            "labels": {
                "nexus.managed": "true",
                "nexus.manager_id": manager_id,
                "nexus.project_id": config.project_id,
                "nexus.session_id": session_id,
                "nexus.expires_at": expires_at.isoformat().replace("+00:00", "Z"),
            },
            "config": config,
        }
        self.created.append(record)
        self.containers[cid] = record
        return cid

    async def exec_command(
        self,
        container_id: str,
        command: str,
        *,
        shell: str = "/bin/sh",
        workdir: str = "/workspace",
        env: dict[str, str] | None = None,
        timeout_seconds: int = 30,
        max_output_bytes: int = 1_048_576,
    ) -> ExecOutput:
        self.executed.append(
            {
                "container_id": container_id,
                "command": command,
                "workdir": workdir,
                "timeout_seconds": timeout_seconds,
            }
        )
        return self.next_exec_output

    async def open_interactive(
        self,
        container_id: str,
        *,
        shell: str = "/bin/sh",
        command: list[str] | None = None,
        workdir: str = "/workspace",
        env: dict[str, str] | None = None,
        cols: int = 80,
        rows: int = 24,
        use_tty: bool = True,
    ) -> _FakeInteractiveTransport:
        transport = _FakeInteractiveTransport()
        self.last_transport = transport
        return transport

    async def inspect_container(self, container_id: str) -> dict[str, Any] | None:
        item = self.containers.get(container_id)
        if item is None:
            return None
        return {
            "Id": container_id,
            "State": {"Running": item["state"] == "running", "Status": item["state"]},
            "Config": {"Labels": item["labels"]},
        }

    async def remove_container(self, container_id: str, *, force: bool = True) -> None:
        self.removed.append((container_id, force))
        self.containers.pop(container_id, None)

    async def list_managed_containers(
        self, *, manager_id: str | None = None
    ) -> list[dict[str, Any]]:
        return list(self.containers.values())


@contextmanager
def _isolated_api_env(
    tmp_path: Path,
    *,
    docker_available: bool = True,
) -> Iterator[tuple[TestClient, _MockContainerRuntime, Path, Engine]]:
    """Run FastAPI TestClient against an isolated SQLite DB, workspace root, and mock sandbox."""
    db_file = tmp_path / "test_phase3_api.db"
    workspaces_root = tmp_path / "workspaces"
    workspaces_root.mkdir(parents=True, exist_ok=True)

    sync_engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(sync_engine)

    original_url = db_manager.database_url
    original_workspaces_root = settings.NEXUS_WORKSPACES_ROOT

    if db_manager.is_initialized:
        asyncio.run(db_manager.shutdown())
    db_manager.database_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    settings.NEXUS_WORKSPACES_ROOT = str(workspaces_root)

    runtime = _MockContainerRuntime(docker_available=docker_available)
    sandbox_mgr = SandboxManager(workspaces_root=workspaces_root, runtime=runtime)

    tool_service.configure(
        sandbox_manager=sandbox_mgr,
        browser_backend=FakeBrowserBackend(),
    )
    terminal_session_manager.configure(sandbox_manager=sandbox_mgr)
    model_service.reset_runtime_state()
    event_bus.clear_history()

    try:
        with TestClient(app) as client:
            yield client, runtime, workspaces_root, sync_engine
    finally:
        tool_service.reset()
        terminal_session_manager.reset()
        model_service.reset_runtime_state()
        event_bus.clear_history()
        if db_manager.is_initialized:
            asyncio.run(db_manager.shutdown())
        db_manager.database_url = original_url
        settings.NEXUS_WORKSPACES_ROOT = original_workspaces_root
        sync_engine.dispose()


def _login_admin(client: TestClient) -> None:
    res = client.post(
        "/api/v1/auth/login",
        json={
            "email": settings.NEXUS_ADMIN_EMAIL,
            "password": settings.NEXUS_ADMIN_PASSWORD,
        },
    )
    assert res.status_code == 200


def _create_user_token(sync_engine: Engine, *, email: str, role: str) -> str:
    raw_tok = generate_session_token()
    with SyncSession(sync_engine) as db:
        user = User(
            email=email,
            username=email.split("@")[0],
            password_hash=hash_password("UserPass123!"),
            role=role,
            is_active=True,
            is_superuser=False,
        )
        db.add(user)
        db.flush()
        db.add(
            Session(
                user_id=user.id,
                token_hash=hash_session_token(raw_tok, settings.NEXUS_SECRET_KEY),
                expires_at=datetime.now(UTC) + timedelta(hours=2),
                status="active",
                scope="user",
            )
        )
        db.commit()
    return raw_tok


def test_tools_list_invoke_redaction_and_execution_history(tmp_path: Path) -> None:
    with _isolated_api_env(tmp_path) as (client, _runtime, workspaces_root, sync_engine):
        # 1. Protected endpoints require auth
        assert client.get("/api/v1/tools").status_code == 401
        assert client.get("/api/v1/tools/executions").status_code == 401
        unauth_invoke = client.post(
            "/api/v1/tools/filesystem/invoke",
            json={"action": "list_dir", "arguments": {"path": "."}},
        )
        assert unauth_invoke.status_code == 401

        _login_admin(client)

        # 2. List all 8 tools
        tools_res = client.get("/api/v1/tools")
        assert tools_res.status_code == 200
        tools_data = tools_res.json()
        assert {item["identifier"] for item in tools_data} == set(ALL_TOOL_IDS)

        # 3. Unknown tool -> 404 ErrorEnvelope
        missing_res = client.post(
            "/api/v1/tools/nonexistent/invoke",
            json={"action": "run", "arguments": {}},
        )
        assert missing_res.status_code == 404
        assert missing_res.json()["error"]["code"] == "TOOL_NOT_FOUND"

        # 4. Invoke filesystem create_file as 'coder' with secret-laden content
        secret_text = "token=ghp_1234567890abcdefghij1234 sk-ant-1234567890abcdef1234"
        create_res = client.post(
            "/api/v1/tools/filesystem/invoke",
            json={
                "agent_id": "coder",
                "project_id": "alpha",
                "action": "create_file",
                "arguments": {
                    "path": "notes/creds.txt",
                    "content": f"Bearer supersecret_bearer_token_999 {secret_text}",
                },
            },
        )
        assert create_res.status_code == 200
        body = create_res.json()
        assert body["success"] is True
        assert body["status"] == "completed"
        assert (workspaces_root / "alpha" / "notes" / "creds.txt").is_file()

        # 5. Planner lacks write capability -> 403 PERMISSION_DENIED
        deny_res = client.post(
            "/api/v1/tools/filesystem/invoke",
            json={
                "agent_id": "planner",
                "project_id": "alpha",
                "action": "create_file",
                "arguments": {"path": "blocked.txt", "content": "nope"},
            },
        )
        assert deny_res.status_code == 403
        assert deny_res.json()["error"]["code"] == "PERMISSION_DENIED"

        # 6. Execution history + AuditLog persisted with secrets redacted
        hist_res = client.get("/api/v1/tools/executions")
        assert hist_res.status_code == 200
        records = hist_res.json()
        assert len(records) == 2
        statuses = {r["status"] for r in records}
        assert statuses == {"completed", "denied"}
        serialized_hist = str(records)
        assert "supersecret_bearer_token_999" not in serialized_hist
        assert "ghp_1234567890abcdefghij1234" not in serialized_hist
        assert "sk-ant-1234567890abcdef1234" not in serialized_hist
        assert "[REDACTED]" in serialized_hist

        with SyncSession(sync_engine) as db:
            audits = db.execute(select(AuditLog)).scalars().all()
            tool_audits = [a for a in audits if a.action.startswith("tool.")]
            assert len(tool_audits) >= 2
            audit_dump = str([a.details for a in tool_audits])
            assert "supersecret_bearer_token_999" not in audit_dump
            assert "ghp_1234567890abcdefghij1234" not in audit_dump
            assert "sk-ant-1234567890abcdef1234" not in audit_dump


def test_tool_approval_gate_single_use_tampering_and_policy_override(tmp_path: Path) -> None:
    with _isolated_api_env(tmp_path) as (client, runtime, _workspaces_root, sync_engine):
        _login_admin(client)

        # 1. Coder requests terminal exec with network_enabled=True -> 202 waiting_approval
        args = {"command": "curl https://api.example.com", "network_enabled": True}
        pending_res = client.post(
            "/api/v1/tools/terminal/invoke",
            json={
                "agent_id": "coder",
                "project_id": "beta",
                "action": "exec",
                "arguments": args,
            },
        )
        assert pending_res.status_code == 202
        pending_data = pending_res.json()
        assert pending_data["status"] == "waiting_approval"
        approval_id = pending_data["approval_id"]
        assert approval_id

        assert any(e["event_type"] == "approval.requested" for e in event_bus.recent_events(20))

        # 2. Approve via /api/v1/approvals/{approval_id}/decide
        decide_res = client.post(
            f"/api/v1/approvals/{approval_id}/decide",
            json={"decision": "approved", "reason": "Verified safe network call"},
        )
        assert decide_res.status_code == 200
        assert decide_res.json()["status"] == "approved"

        # 3. Payload tampering (different command) MUST be rejected with 403
        tampered_res = client.post(
            "/api/v1/tools/terminal/invoke",
            json={
                "agent_id": "coder",
                "project_id": "beta",
                "action": "exec",
                "arguments": {"command": "rm -rf /", "network_enabled": True},
                "approval_id": approval_id,
            },
        )
        assert tampered_res.status_code == 403
        assert tampered_res.json()["error"]["code"] == "PERMISSION_DENIED"

        # 4. Exact matching invocation succeeds (200) and consumes single-use approval
        ok_res = client.post(
            "/api/v1/tools/terminal/invoke",
            json={
                "agent_id": "coder",
                "project_id": "beta",
                "action": "exec",
                "arguments": args,
                "approval_id": approval_id,
            },
        )
        assert ok_res.status_code == 200
        assert ok_res.json()["success"] is True
        assert runtime.executed[-1]["command"] == "curl https://api.example.com"

        # 5. Replay of same approval_id MUST fail closed with 403
        replay_res = client.post(
            "/api/v1/tools/terminal/invoke",
            json={
                "agent_id": "coder",
                "project_id": "beta",
                "action": "exec",
                "arguments": args,
                "approval_id": approval_id,
            },
        )
        assert replay_res.status_code == 403
        assert replay_res.json()["error"]["code"] == "PERMISSION_DENIED"

        # Verify consumed_at persisted and insert DB PermissionPolicy override
        with SyncSession(sync_engine) as db:
            row = db.execute(
                select(Approval).where(Approval.id == uuid.UUID(approval_id))
            ).scalar_one()
            assert row.payload.get("consumed_at") is not None

            db.add(
                PermissionPolicy(
                    actor_pattern="coder",
                    tool_id="filesystem",
                    action_pattern="delete_file",
                    decision="deny",
                    priority=10,
                    description="Block coder file deletions",
                    status="active",
                )
            )
            db.commit()

        # 6. DB PermissionPolicy deny overrides coder's write capability
        policy_deny = client.post(
            "/api/v1/tools/filesystem/invoke",
            json={
                "agent_id": "coder",
                "project_id": "beta",
                "action": "delete_file",
                "arguments": {"path": "anything.txt"},
            },
        )
        assert policy_deny.status_code == 403
        assert policy_deny.json()["error"]["code"] == "PERMISSION_DENIED"

        # 7. Human principal (no agent_id) maps to 'human-operator' for admin
        human_res = client.post(
            "/api/v1/tools/filesystem/invoke",
            json={
                "project_id": "beta",
                "action": "create_file",
                "arguments": {"path": "human.txt", "content": "hello"},
            },
        )
        assert human_res.status_code == 200
        execs = client.get("/api/v1/tools/executions?agent_id=human-operator").json()
        assert len(execs) >= 1
        assert execs[0]["calling_agent"] == "human-operator"

        # 8. Non-owner user maps to 'user-viewer' (READ max level) -> write escalates to 202
        viewer_tok = _create_user_token(sync_engine, email="viewer@nexus.local", role="viewer")
        viewer_res = client.post(
            "/api/v1/tools/filesystem/invoke",
            headers={"Authorization": f"Bearer {viewer_tok}"},
            json={
                "project_id": "beta",
                "action": "create_file",
                "arguments": {"path": "viewer.txt", "content": "need approval"},
            },
        )
        assert viewer_res.status_code == 202
        assert viewer_res.json()["status"] == "waiting_approval"


def test_terminal_rest_and_websocket_streaming_ownership_and_cleanup(tmp_path: Path) -> None:
    with _isolated_api_env(tmp_path) as (client, runtime, _workspaces_root, sync_engine):
        # 1. Unauthenticated WS closes with 1008
        with pytest.raises(WebSocketDisconnect) as unauth_ws_exc:
            with client.websocket_connect("/api/v1/terminal/ws/unauth-sess"):
                pass
        assert unauth_ws_exc.value.code == 1008

        # 2. Unauthenticated REST terminal calls fail with 401
        unauth_create = client.post("/api/v1/terminal/sessions", json={"project_id": "default"})
        assert unauth_create.status_code == 401
        assert client.get("/api/v1/terminal/sessions").status_code == 401

        _login_admin(client)

        # 3. Invalid project_id traversal rejected with 400
        bad_proj = client.post("/api/v1/terminal/sessions", json={"project_id": "../escape"})
        assert bad_proj.status_code == 400

        # 4. Create terminal session via REST
        create_res = client.post(
            "/api/v1/terminal/sessions",
            json={"project_id": "proj-term", "cols": 100, "rows": 30},
        )
        assert create_res.status_code == 201
        sess_data = create_res.json()
        session_id = sess_data["session_id"]
        assert sess_data["project_id"] == "proj-term"
        assert sess_data["sandbox_id"] == f"cid-{session_id}"
        assert sess_data["ws_url"] == f"/api/v1/terminal/ws/{session_id}"

        listed = client.get("/api/v1/terminal/sessions").json()
        assert [s["session_id"] for s in listed] == [session_id]

        # 5. Connect over WS -> connected frame, interactive stdin/stdout/stderr, resize, signal, exec
        runtime.next_exec_output = ExecOutput(
            exit_code=0,
            stdout="hello from sandbox\n",
            stderr="minor warning\n",
            timed_out=False,
            duration_ms=11,
        )
        with client.websocket_connect(
            f"/api/v1/terminal/ws/{session_id}?project_id=proj-term&cols=100&rows=30"
        ) as ws:
            connected = ws.receive_json()
            assert connected["type"] == "connected"
            assert connected["session_id"] == session_id
            assert connected["workdir"] == "/workspace"

            # Ping / Pong
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}

            # Interactive input -> streamed stdout from FakeInteractiveTransport
            ws.send_json({"type": "input", "data": "pwd\n"})
            out_frame = ws.receive_json()
            assert out_frame["type"] == "stdout"
            assert "echo:pwd\n" in out_frame["data"]

            # Resize & Signal
            ws.send_json({"type": "resize", "cols": 132, "rows": 40})
            ws.send_json({"type": "signal", "signal": "SIGINT"})

            # Exec command with secret in command -> streams stdout/stderr/exit and redacts in DB
            ws.send_json(
                {
                    "type": "exec",
                    "command": "curl -H 'Authorization: Bearer ws_secret_jwt_987654' https://x.test",
                }
            )
            f1 = ws.receive_json()
            f2 = ws.receive_json()
            f3 = ws.receive_json()
            assert f1 == {
                "type": "stdout",
                "session_id": session_id,
                "data": "hello from sandbox\n",
            }
            assert f2 == {
                "type": "stderr",
                "session_id": session_id,
                "data": "minor warning\n",
            }
            assert f3["type"] == "exit"
            assert f3["exit_code"] == 0

            # Timeout command returns timed_out=True & exit_code=124
            runtime.next_exec_output = ExecOutput(
                exit_code=124,
                stdout="",
                stderr="timed out",
                timed_out=True,
                duration_ms=1000,
            )
            ws.send_json({"type": "exec", "command": "sleep 30", "timeout_seconds": 1})
            tf1 = ws.receive_json()
            tf2 = ws.receive_json()
            assert tf1["type"] == "stderr"
            assert tf2["type"] == "exit"
            assert tf2["exit_code"] == 124
            assert tf2["timed_out"] is True

        assert runtime.last_transport is not None
        assert (132, 40) in runtime.last_transport.resized_to
        assert "SIGINT" in runtime.last_transport.signals

        # Container stays alive on WS disconnect (not terminated)
        assert f"cid-{session_id}" in runtime.containers

        # 6. Second user rejected on WS (1008) and REST DELETE (403)
        other_token = _create_user_token(sync_engine, email="other@nexus.local", role="owner")
        with pytest.raises(WebSocketDisconnect) as owner_exc:
            with client.websocket_connect(
                f"/api/v1/terminal/ws/{session_id}?token={other_token}"
            ):
                pass
        assert owner_exc.value.code == 1008

        del_denied = client.delete(
            f"/api/v1/terminal/sessions/{session_id}",
            headers={"Authorization": f"Bearer {other_token}"},
        )
        assert del_denied.status_code == 403

        # 7. Reconnect as original owner & explicitly terminate -> destroys container
        with client.websocket_connect(f"/api/v1/terminal/ws/{session_id}") as ws2:
            conn2 = ws2.receive_json()
            assert conn2["type"] == "connected"
            ws2.send_json({"type": "terminate"})
            closed_frame = ws2.receive_json()
            assert closed_frame == {
                "type": "closed",
                "session_id": session_id,
                "reason": "terminated",
            }

        assert (f"cid-{session_id}", True) in runtime.removed
        assert client.get("/api/v1/terminal/sessions").json() == []

        # 8. REST DELETE on a fresh session destroys container
        sess2 = client.post("/api/v1/terminal/sessions", json={"project_id": "proj-term"}).json()
        sid2 = sess2["session_id"]
        del_ok = client.delete(f"/api/v1/terminal/sessions/{sid2}")
        assert del_ok.status_code == 200
        assert del_ok.json()["deleted"] is True
        assert (f"cid-{sid2}", True) in runtime.removed

        # 9. Verify ToolExecution & AuditLog recorded and redacted secrets
        with SyncSession(sync_engine) as db:
            exec_rows = (
                db.execute(select(ToolExecution).where(ToolExecution.tool_id == "terminal"))
                .scalars()
                .all()
            )
            actions = {r.action for r in exec_rows}
            assert {"open_session", "exec", "close_session"} <= actions
            dump = str([r.sanitized_input for r in exec_rows])
            assert "ws_secret_jwt_987654" not in dump
            assert str(redact_secrets("Bearer ws_secret_jwt_987654")) in dump


def test_terminal_sandbox_unavailable_returns_error_frame_and_503(tmp_path: Path) -> None:
    with _isolated_api_env(tmp_path, docker_available=False) as (
        client,
        _runtime,
        _ws_root,
        _sync_engine,
    ):
        _login_admin(client)

        # REST returns 503 SANDBOX_UNAVAILABLE
        rest_res = client.post("/api/v1/terminal/sessions", json={"project_id": "default"})
        assert rest_res.status_code == 503
        assert rest_res.json()["error"]["code"] == "SANDBOX_UNAVAILABLE"

        # WS sends structured SANDBOX_UNAVAILABLE error frame and closes cleanly (no host fallback)
        with client.websocket_connect("/api/v1/terminal/ws/down-sess") as ws:
            err_frame = ws.receive_json()
            assert err_frame["type"] == "error"
            assert err_frame["code"] == "SANDBOX_UNAVAILABLE"
            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()


def test_impersonation_preauth_mkdir_execution_scoping_and_approval_guards(
    tmp_path: Path,
) -> None:
    with _isolated_api_env(tmp_path) as (client, _runtime, workspaces_root, sync_engine):
        _login_admin(client)

        # Admin runs an allowed tool in owner-proj
        admin_ok = client.post(
            "/api/v1/tools/filesystem/invoke",
            json={
                "agent_id": "coder",
                "project_id": "owner-proj",
                "action": "create_file",
                "arguments": {"path": "owner.txt", "content": "owner-only"},
            },
        )
        assert admin_ok.status_code == 200
        assert (workspaces_root / "owner-proj" / "owner.txt").is_file()

        # Planner denied -> no directory created on disk
        planner_deny = client.post(
            "/api/v1/tools/filesystem/invoke",
            json={
                "agent_id": "planner",
                "project_id": "denied-proj",
                "action": "create_file",
                "arguments": {"path": "blocked.txt", "content": "nope"},
            },
        )
        assert planner_deny.status_code == 403
        assert planner_deny.json()["error"]["code"] == "PERMISSION_DENIED"
        assert not (workspaces_root / "denied-proj").exists()

        viewer_tok = _create_user_token(sync_engine, email="viewer2@nexus.local", role="viewer")
        member_tok = _create_user_token(sync_engine, email="member2@nexus.local", role="member")

        # 1. Non-owner (viewer) impersonating privileged agent 'coder' -> 403 & no mkdir
        impersonate_res = client.post(
            "/api/v1/tools/filesystem/invoke",
            headers={"Authorization": f"Bearer {viewer_tok}"},
            json={
                "agent_id": "coder",
                "project_id": "impersonated-proj",
                "action": "create_file",
                "arguments": {"path": "pwn.txt", "content": "escalated"},
            },
        )
        assert impersonate_res.status_code == 403
        assert impersonate_res.json()["error"]["code"] == "PERMISSION_DENIED"
        assert not (workspaces_root / "impersonated-proj").exists()

        # 2. Viewer without agent_id escalates write to 202 without creating directory
        viewer_pending = client.post(
            "/api/v1/tools/filesystem/invoke",
            headers={"Authorization": f"Bearer {viewer_tok}"},
            json={
                "project_id": "pending-proj",
                "action": "create_file",
                "arguments": {"path": "req.txt", "content": "wait"},
            },
        )
        assert viewer_pending.status_code == 202
        approval_id = viewer_pending.json()["approval_id"]
        assert not (workspaces_root / "pending-proj").exists()

        # 3. Non-owner cannot decide approvals -> 403
        viewer_decide = client.post(
            f"/api/v1/approvals/{approval_id}/decide",
            headers={"Authorization": f"Bearer {viewer_tok}"},
            json={"decision": "approved", "reason": "Self-approve attempt"},
        )
        assert viewer_decide.status_code == 403

        # 4. Owner can decide once (200), but re-deciding non-pending approval fails (409)
        owner_decide = client.post(
            f"/api/v1/approvals/{approval_id}/decide",
            json={"decision": "approved", "reason": "Owner approved"},
        )
        assert owner_decide.status_code == 200
        assert owner_decide.json()["status"] == "approved"

        redecide = client.post(
            f"/api/v1/approvals/{approval_id}/decide",
            json={"decision": "rejected", "reason": "Too late"},
        )
        assert redecide.status_code == 409

        # 5. Member runs read-only action in member-proj
        member_read = client.post(
            "/api/v1/tools/filesystem/invoke",
            headers={"Authorization": f"Bearer {member_tok}"},
            json={
                "project_id": "member-proj",
                "action": "list_dir",
                "arguments": {"path": "."},
            },
        )
        assert member_read.status_code == 200
        assert (workspaces_root / "member-proj").is_dir()

        # 6. Execution history scoping: viewer sees only viewer's, member sees only member's
        admin_execs = client.get("/api/v1/tools/executions").json()
        viewer_execs = client.get(
            "/api/v1/tools/executions",
            headers={"Authorization": f"Bearer {viewer_tok}"},
        ).json()
        member_execs = client.get(
            "/api/v1/tools/executions",
            headers={"Authorization": f"Bearer {member_tok}"},
        ).json()

        assert len(admin_execs) > len(viewer_execs)
        assert len(viewer_execs) >= 1
        assert all(rec["calling_agent"] == "user-viewer" for rec in viewer_execs)
        assert len(member_execs) == 1
        assert member_execs[0]["calling_agent"] == "user-member"


def test_terminal_ttl_cleanup_network_escalation_and_two_tab_ws_robustness(
    tmp_path: Path,
) -> None:
    with _isolated_api_env(tmp_path) as (client, runtime, workspaces_root, _sync_engine):
        _login_admin(client)

        # 1. SANDBOX_NETWORK_ENABLED=True escalates terminal session & WS to 202 / APPROVAL_REQUIRED
        orig_network_enabled = settings.SANDBOX_NETWORK_ENABLED
        settings.SANDBOX_NETWORK_ENABLED = True
        try:
            rest_esc = client.post("/api/v1/terminal/sessions", json={"project_id": "net-proj"})
            assert rest_esc.status_code == 202
            esc_body = rest_esc.json()
            assert esc_body["status"] == "waiting_approval"
            assert esc_body["code"] == "APPROVAL_REQUIRED"
            assert esc_body["approval_id"]
            assert not (workspaces_root / "net-proj").exists()

            with client.websocket_connect(
                "/api/v1/terminal/ws/net-ws-sess?project_id=net-ws-proj"
            ) as ws_net:
                err_net = ws_net.receive_json()
                assert err_net["type"] == "error"
                assert err_net["code"] == "APPROVAL_REQUIRED"
                with pytest.raises(WebSocketDisconnect):
                    ws_net.receive_json()
        finally:
            settings.SANDBOX_NETWORK_ENABLED = orig_network_enabled

        # 2. TerminalSessionManager.cleanup_expired_sessions() prunes expired sessions
        keep_res = client.post("/api/v1/terminal/sessions", json={"project_id": "keep-proj"})
        exp_res = client.post("/api/v1/terminal/sessions", json={"project_id": "exp-proj"})
        assert keep_res.status_code == 201
        assert exp_res.status_code == 201
        sid_keep = keep_res.json()["session_id"]
        sid_exp = exp_res.json()["session_id"]

        past = datetime.now(UTC) - timedelta(seconds=10)
        exp_managed = terminal_session_manager.get_session(sid_exp)
        assert exp_managed is not None
        exp_managed.expires_at = past
        terminal_session_manager.sandbox_manager.get_session(sid_exp).expires_at = past

        portal = getattr(client, "portal", None)
        if portal is not None:
            cleaned = portal.call(terminal_session_manager.cleanup_expired_sessions)
        else:
            cleaned = asyncio.run(terminal_session_manager.cleanup_expired_sessions())
        assert cleaned == 1
        assert terminal_session_manager.get_session(sid_exp) is None
        assert terminal_session_manager.get_session(sid_keep) is not None
        assert (f"cid-{sid_exp}", True) in runtime.removed
        assert f"cid-{sid_exp}" not in runtime.containers
        assert f"cid-{sid_keep}" in runtime.containers

        listed = client.get("/api/v1/terminal/sessions").json()
        assert [item["session_id"] for item in listed] == [sid_keep]

        # 3. Two-tab WS detach_shell must NOT kill newer tab's active shell
        ws1_cm = client.websocket_connect(f"/api/v1/terminal/ws/{sid_keep}")
        ws1 = ws1_cm.__enter__()
        assert ws1.receive_json()["type"] == "connected"
        managed_keep = terminal_session_manager.get_session(sid_keep)
        assert managed_keep is not None
        shell1 = managed_keep.active_shell
        assert shell1 is not None

        ws2_cm = client.websocket_connect(f"/api/v1/terminal/ws/{sid_keep}")
        ws2 = ws2_cm.__enter__()
        try:
            assert ws2.receive_json()["type"] == "connected"
            shell2 = managed_keep.active_shell
            assert shell2 is not None
            assert shell2 is not shell1

            # Close older tab while newer tab stays open
            ws1_cm.__exit__(None, None, None)

            assert managed_keep.active_shell is shell2
            assert not shell2.closed

            ws2.send_json({"type": "input", "data": "tab2-alive\n"})
            out_frame = ws2.receive_json()
            assert out_frame["type"] == "stdout"
            assert "echo:tab2-alive\n" in out_frame["data"]

            # 4. Binary WS frame & non-JSON text frame handled cleanly without crashing
            ws2.send_bytes(b"\x00\x01\x02binary")
            bin_err = ws2.receive_json()
            assert bin_err["type"] == "error"
            assert bin_err["code"] == "INVALID_FRAME"

            ws2.send_text("{broken-json")
            txt_err = ws2.receive_json()
            assert txt_err["type"] == "error"
            assert txt_err["code"] == "INVALID_FRAME"

            # 5. Invalid timeout_seconds (bool and out-of-range) rejected with INVALID_TIMEOUT
            ws2.send_json({"type": "exec", "command": "echo hi", "timeout_seconds": True})
            bool_err = ws2.receive_json()
            assert bool_err["type"] == "error"
            assert bool_err["code"] == "INVALID_TIMEOUT"

            ws2.send_json({"type": "exec", "command": "echo hi", "timeout_seconds": 9999})
            range_err = ws2.receive_json()
            assert range_err["type"] == "error"
            assert range_err["code"] == "INVALID_TIMEOUT"

            # 6. SandboxError on write_stdin sends structured error frame without crashing WS
            async def _fail_write(_data: bytes) -> None:
                raise SandboxError("stdin pipe closed", code="STDIN_PIPE_CLOSED")

            assert runtime.last_transport is not None
            runtime.last_transport.write = _fail_write  # type: ignore[method-assign]
            ws2.send_json({"type": "input", "data": "broken\n"})
            stdin_err = ws2.receive_json()
            assert stdin_err["type"] == "error"
            assert stdin_err["code"] == "STDIN_PIPE_CLOSED"

            ws2.send_json({"type": "ping"})
            assert ws2.receive_json() == {"type": "pong"}
        finally:
            ws2_cm.__exit__(None, None, None)
