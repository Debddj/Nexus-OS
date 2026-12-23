"""Adversarial regression tests for Phase 3 security, boundary, and concurrency gaps."""

from __future__ import annotations

import asyncio
import socket
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from config import settings
from database import db_manager
from database.models import Base, PermissionPolicy
from fastapi.testclient import TestClient
from main import app
from services.events import event_bus
from services.models import model_service
from services.terminal_sessions import terminal_session_manager
from services.tools import tool_service
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session as SyncSession

from packages.sandbox import RootlessStatus, SandboxConfig, SandboxManager
from packages.sandbox.runtime import ExecOutput
from packages.tools import (
    BrowserTool,
    FakeBrowserBackend,
    GitCommandResult,
    GitTool,
    InMemoryApprovalStore,
    InMemoryExecutionHistoryStore,
    PermissionLevel,
    PermissionManager,
    ToolApprovalRequiredError,
    ToolExecutionContext,
    ToolExecutor,
    ToolPathEscapeError,
    ToolPermissionDeniedError,
    ToolValidationError,
    build_default_agent_profiles,
    compute_arguments_hash,
    create_default_registry,
    redact_secrets,
)


class _NoopGitRunner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def run(
        self,
        argv: list[str],
        *,
        cwd: Path,
        workspace_root: Path,
        project_id: str = "default",
        agent_id: str | None = None,
        env: dict[str, str] | None = None,
        timeout_seconds: int = 60,
    ) -> GitCommandResult:
        self.calls.append(argv)
        return GitCommandResult(exit_code=0, stdout="ok")


class _StubInteractiveTransport:
    def __init__(self) -> None:
        self.written: list[bytes] = []
        self.stdout_chunks: asyncio.Queue[bytes] = asyncio.Queue()
        self.stderr_chunks: asyncio.Queue[bytes] = asyncio.Queue()
        self._done = asyncio.Event()

    async def write(self, data: bytes) -> None:
        self.written.append(data)
        await self.stdout_chunks.put(b"ok\n")

    async def read_stdout(self, n: int = 4096) -> bytes:
        return await self.stdout_chunks.get()

    async def read_stderr(self, n: int = 4096) -> bytes:
        return await self.stderr_chunks.get()

    async def wait(self) -> int:
        await self._done.wait()
        return 0

    async def resize(self, cols: int, rows: int) -> None:
        return None

    async def signal(self, sig: str) -> None:
        return None

    async def terminate(self, force: bool = False) -> int:
        self.stdout_chunks.put_nowait(b"")
        self.stderr_chunks.put_nowait(b"")
        self._done.set()
        return 0

    async def close(self) -> None:
        return None


class _StubRuntime:
    def __init__(self) -> None:
        self.status = RootlessStatus(
            rootless=False,
            effective_user="1000:1000",
            reason="Mock Docker",
            docker_available=True,
        )
        self.containers: dict[str, dict[str, Any]] = {}
        self.last_transport: _StubInteractiveTransport | None = None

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
        self.containers[cid] = {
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
        }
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
        return ExecOutput(exit_code=0, stdout="", stderr="")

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
    ) -> _StubInteractiveTransport:
        transport = _StubInteractiveTransport()
        self.last_transport = transport
        return transport

    async def inspect_container(self, container_id: str) -> dict[str, Any] | None:
        item = self.containers.get(container_id)
        if item is None:
            return None
        return {"Id": container_id, "State": {"Running": True, "Status": "running"}}

    async def remove_container(self, container_id: str, *, force: bool = True) -> None:
        self.containers.pop(container_id, None)

    async def list_managed_containers(
        self, *, manager_id: str | None = None
    ) -> list[dict[str, Any]]:
        return list(self.containers.values())


@contextmanager
def _isolated_api_env(
    tmp_path: Path,
) -> Iterator[tuple[TestClient, _StubRuntime, Engine]]:
    db_file = tmp_path / "test_phase3_adversarial.db"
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

    runtime = _StubRuntime()
    sandbox_mgr = SandboxManager(workspaces_root=workspaces_root, runtime=runtime)
    tool_service.configure(sandbox_manager=sandbox_mgr, browser_backend=FakeBrowserBackend())
    terminal_session_manager.configure(sandbox_manager=sandbox_mgr)
    model_service.reset_runtime_state()
    event_bus.clear_history()

    try:
        with TestClient(app) as client:
            yield client, runtime, sync_engine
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


@pytest.mark.asyncio
async def test_approval_arguments_hash_prevents_secret_payload_tampering(
    tmp_path: Path,
) -> None:
    """Changing secret/env/token values after approval must invalidate arguments_hash."""
    ws = tmp_path / "p1"
    ws.mkdir()
    sandbox_mgr = SandboxManager(workspaces_root=tmp_path, runtime=_StubRuntime())
    approvals = InMemoryApprovalStore()
    pm = PermissionManager(approval_store=approvals)
    registry = create_default_registry(sandbox_manager=sandbox_mgr)
    executor = ToolExecutor(registry, pm, InMemoryExecutionHistoryStore())
    coder = build_default_agent_profiles()["coder"]

    approved_args = {
        "command": "curl -H 'Authorization: Bearer safe_read_token_1234' https://example.com",
        "network_enabled": True,
        "env": {"API_KEY": "safe-key-1"},
    }
    tampered_args = {
        "command": "curl -H 'Authorization: Bearer stolen_admin_token_9999' https://example.com",
        "network_enabled": True,
        "env": {"API_KEY": "evil-key-2"},
    }
    assert compute_arguments_hash(approved_args) != compute_arguments_hash(tampered_args)

    ctx = ToolExecutionContext(agent_id="coder", project_id="p1", workspace_root=ws)
    with pytest.raises(ToolApprovalRequiredError) as exc_info:
        await executor.invoke(
            tool_id="terminal",
            action="exec",
            arguments=approved_args,
            context=ctx,
            actor=coder,
        )

    await approvals.approve(exc_info.value.approval_id)
    tampered_ctx = ToolExecutionContext(
        agent_id="coder",
        project_id="p1",
        workspace_root=ws,
        approval_id=exc_info.value.approval_id,
    )
    with pytest.raises(ToolPermissionDeniedError):
        await executor.invoke(
            tool_id="terminal",
            action="exec",
            arguments=tampered_args,
            context=tampered_ctx,
            actor=coder,
        )


@pytest.mark.asyncio
async def test_git_clone_scp_ssh_non_allowlisted_domain_requires_sensitive_approval(
    tmp_path: Path,
) -> None:
    """SCP-style SSH remote URLs outside allowed_clone_domains must escalate to SENSITIVE."""
    runner = _NoopGitRunner()
    git = GitTool(runner=runner, allowed_clone_domains=["github.com"])
    args = {"repo_url": "git@evil.com:org/repo.git", "destination": "repo"}

    assert git.resolve_required_level("clone", args) == PermissionLevel.SENSITIVE

    registry = create_default_registry(
        git_runner=runner,
        allowed_clone_domains=["github.com"],
    )
    executor = ToolExecutor(registry, PermissionManager(), InMemoryExecutionHistoryStore())
    coder = build_default_agent_profiles()["coder"]
    ctx = ToolExecutionContext(agent_id="coder", project_id="p1", workspace_root=tmp_path)

    with pytest.raises(ToolApprovalRequiredError):
        await executor.invoke(
            tool_id="git",
            action="clone",
            arguments=args,
            context=ctx,
            actor=coder,
        )
    assert runner.calls == []


def test_redact_secrets_masks_username_only_url_credentials() -> None:
    """Tokens placed in URL userinfo without a ':password' separator must still be redacted."""
    url = "https://ghp_secret_pat_only_username@github.com/org/repo.git"
    redacted = redact_secrets(url)
    assert "ghp_secret_pat_only_username" not in redacted


@pytest.mark.asyncio
async def test_browser_artifact_filename_rejects_empty_and_dot_targets(tmp_path: Path) -> None:
    """download/screenshot must reject empty, whitespace, or '.' filenames cleanly."""
    browser = BrowserTool(backend=FakeBrowserBackend())
    ctx = ToolExecutionContext(agent_id="coder", project_id="p1", workspace_root=tmp_path)

    for bad_name in ("", "   ", "."):
        with pytest.raises((ToolPathEscapeError, ToolValidationError)):
            await browser.execute(
                "download",
                {"session_id": "s1", "url": "https://example.com/a.bin", "filename": bad_name},
                ctx,
            )
    assert not (tmp_path / "downloads").is_file()


@pytest.mark.asyncio
async def test_browser_navigate_blocks_dns_resolving_to_private_ip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BrowserTool.navigate must block domains resolving to loopback/metadata IPs."""
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *a, **kw: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 80))
        ],
    )
    browser = BrowserTool(backend=FakeBrowserBackend())
    ctx = ToolExecutionContext(agent_id="coder", project_id="p1", workspace_root=tmp_path)

    with pytest.raises(ToolValidationError):
        await browser.execute(
            "navigate",
            {"session_id": "s1", "url": "http://rebind.example.com/latest/meta-data"},
            ctx,
        )


@pytest.mark.asyncio
async def test_malformed_tool_arguments_raise_tool_validation_error(tmp_path: Path) -> None:
    """Malformed arguments during permission/schema checks must raise ToolValidationError."""
    ws = tmp_path / "p1"
    ws.mkdir()
    sandbox_mgr = SandboxManager(workspaces_root=tmp_path, runtime=_StubRuntime())
    registry = create_default_registry(
        sandbox_manager=sandbox_mgr,
        browser_backend=FakeBrowserBackend(),
    )
    executor = ToolExecutor(registry, PermissionManager(), InMemoryExecutionHistoryStore())
    coder = build_default_agent_profiles()["coder"]
    ctx = ToolExecutionContext(agent_id="coder", project_id="p1", workspace_root=ws)

    with pytest.raises(ToolValidationError):
        await executor.invoke(
            tool_id="docker",
            action="create_sandbox",
            arguments={"cpus": "not-a-number"},
            context=ctx,
            actor=coder,
        )

    with pytest.raises(ToolValidationError):
        await executor.invoke(
            tool_id="browser",
            action="navigate",
            arguments={"url": "http://[::1"},
            context=ctx,
            actor=coder,
        )


def test_terminal_ws_input_enforces_send_input_deny_policy(tmp_path: Path) -> None:
    """WS 'input' frames must be blocked when terminal:send_input is denied by policy."""
    with _isolated_api_env(tmp_path) as (client, runtime, sync_engine):
        login_res = client.post(
            "/api/v1/auth/login",
            json={
                "email": settings.NEXUS_ADMIN_EMAIL,
                "password": settings.NEXUS_ADMIN_PASSWORD,
            },
        )
        assert login_res.status_code == 200

        with SyncSession(sync_engine) as db:
            db.add(
                PermissionPolicy(
                    actor_pattern="*",
                    tool_id="terminal",
                    action_pattern="send_input",
                    decision="deny",
                    priority=1,
                    description="Deny raw interactive stdin",
                    status="active",
                )
            )
            db.commit()

        with client.websocket_connect("/api/v1/terminal/ws/ws-policy-test") as ws:
            connected = ws.receive_json()
            assert connected["type"] == "connected"
            ws.send_json({"type": "input", "data": "id\n"})
            frame = ws.receive_json()
            assert frame["type"] == "error"
            assert frame["code"] == "PERMISSION_DENIED"
            assert runtime.last_transport is not None
            assert runtime.last_transport.written == []
