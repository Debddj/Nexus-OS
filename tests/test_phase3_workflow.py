"""Milestone M6: End-to-end multi-step Phase 3 agent workflow acceptance tests."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from packages.contracts import PermissionOutcome
from packages.sandbox import (
    ContainerRuntime,
    RootlessStatus,
    SandboxConfig,
    SandboxManager,
)
from packages.sandbox.pty import InteractiveTransport
from packages.sandbox.runtime import ExecOutput
from packages.tools import (
    AgentCapabilityProfile,
    FakeBrowserBackend,
    InMemoryApprovalStore,
    InMemoryExecutionHistoryStore,
    LocalSafeGitRunner,
    PermissionLevel,
    PermissionManager,
    ToolApprovalRequiredError,
    ToolExecutionContext,
    ToolExecutor,
    ToolPermissionDeniedError,
    build_default_agent_profiles,
    create_default_registry,
)


class _WorkflowInteractiveTransport:
    """Minimal InteractiveTransport satisfying ContainerRuntime.open_interactive."""

    def __init__(self) -> None:
        self.written: list[bytes] = []
        self.closed = False

    async def write(self, data: bytes) -> None:
        self.written.append(data)

    async def read_stdout(self, n: int = 4096) -> bytes:
        return b""

    async def read_stderr(self, n: int = 4096) -> bytes:
        return b""

    async def wait(self) -> int:
        return 0

    async def resize(self, cols: int, rows: int) -> None:
        return None

    async def signal(self, sig: str) -> None:
        return None

    async def terminate(self, force: bool = False) -> int:
        self.closed = True
        return 0

    async def close(self) -> None:
        self.closed = True


class MockContainerRuntime:
    """Deterministic ContainerRuntime mock driving SandboxManager without live Docker."""

    def __init__(self) -> None:
        self.status = RootlessStatus(
            rootless=False,
            effective_user="1000:1000",
            reason="Mock workflow Docker runtime",
            docker_available=True,
        )
        self.containers: dict[str, dict[str, Any]] = {}
        self.executed: list[dict[str, Any]] = []
        self.removed: list[str] = []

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
        cid = f"mock-cid-{session_id}"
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
            "config": config,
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
        self.executed.append(
            {
                "container_id": container_id,
                "command": command,
                "workdir": workdir,
                "timeout_seconds": timeout_seconds,
            }
        )
        if "pytest" in command:
            return ExecOutput(
                exit_code=0,
                stdout="2 passed in 0.14s\n",
                stderr="",
                timed_out=False,
                duration_ms=14,
            )
        return ExecOutput(
            exit_code=0,
            stdout=f"sandbox-executed:{command}\n",
            stderr="",
            timed_out=False,
            duration_ms=5,
        )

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
    ) -> InteractiveTransport:
        return _WorkflowInteractiveTransport()

    async def inspect_container(self, container_id: str) -> dict[str, Any] | None:
        item = self.containers.get(container_id)
        if item is None:
            return None
        return {
            "Id": container_id,
            "Name": f"/{item['name']}",
            "State": {"Running": item["state"] == "running", "Status": item["state"]},
            "Config": {"Labels": item["labels"]},
        }

    async def remove_container(self, container_id: str, *, force: bool = True) -> None:
        self.removed.append(container_id)
        self.containers.pop(container_id, None)

    async def list_managed_containers(
        self, *, manager_id: str | None = None
    ) -> list[dict[str, Any]]:
        return list(self.containers.values())


@pytest.mark.asyncio
async def test_end_to_end_agent_workflow_with_permissions_isolation_and_redacted_history(
    tmp_path: Path,
) -> None:
    workspaces_root = tmp_path / "workspaces"
    project_ws = workspaces_root / "proj-workflow"
    project_ws.mkdir(parents=True)

    # Seed a local Git repository inside the project workspace.
    git_runner = LocalSafeGitRunner()
    init_res = await git_runner.run(
        ["init", "-b", "main"], cwd=project_ws, workspace_root=project_ws
    )
    assert init_res.exit_code == 0
    (project_ws / "app.py").write_text("def greet(name: str) -> str:\n    return f'hi {name}'\n")
    (project_ws / "test_app.py").write_text(
        "from app import greet\n\ndef test_greet():\n    assert greet('nexus') == 'hello nexus'\n"
    )
    add_res = await git_runner.run(["add", "-A"], cwd=project_ws, workspace_root=project_ws)
    assert add_res.exit_code == 0
    commit_res = await git_runner.run(
        ["-c", "user.name=Init", "-c", "user.email=init@nexus.local", "commit", "-m", "init"],
        cwd=project_ws,
        workspace_root=project_ws,
    )
    assert commit_res.exit_code == 0

    runtime = MockContainerRuntime()
    assert isinstance(runtime, ContainerRuntime)
    sandbox_mgr = SandboxManager(workspaces_root=workspaces_root, runtime=runtime)

    browser_backend = FakeBrowserBackend()
    browser_backend.register_page(
        "https://app.example.test/status",
        title="Nexus Demo",
        text="Welcome to Nexus Demo",
        selectors={"#greeting": "Welcome to Nexus Demo", "#name": "", "#save": "Save"},
    )
    browser_backend.register_download(
        "https://app.example.test/report.txt",
        data=b"workflow-artifact-ok",
    )

    registry = create_default_registry(
        sandbox_manager=sandbox_mgr,
        git_runner=git_runner,
        browser_backend=browser_backend,
        allowed_domains=["app.example.test"],
        allowed_download_domains=["app.example.test"],
        allow_localhost=False,
    )

    approvals = InMemoryApprovalStore()
    history = InMemoryExecutionHistoryStore()
    pm = PermissionManager(approval_store=approvals)
    executor = ToolExecutor(registry, pm, history)

    profiles = build_default_agent_profiles()
    coder = profiles["coder"]
    planner = profiles["planner"]
    # Second write-capable agent for concurrent two-agent worktree isolation verification.
    engineer_b = AgentCapabilityProfile(
        agent_id="engineer-b",
        role="engineer",
        is_enabled=True,
        max_permission_level=PermissionLevel.WORKSPACE_WRITE,
        allowed_tools=["read", "write", "shell", "test"],
    )

    def ctx_for(agent_id: str, approval_id: str | None = None) -> ToolExecutionContext:
        return ToolExecutionContext(
            agent_id=agent_id,
            project_id="proj-workflow",
            workspace_root=project_ws,
            approval_id=approval_id,
        )

    # ------------------------------------------------------------------
    # Step 1: Agent inspects workspace (filesystem + git)
    # ------------------------------------------------------------------
    listed = await executor.invoke(
        tool_id="filesystem",
        action="list_dir",
        arguments={"path": ".", "recursive": False},
        context=ctx_for("coder"),
        actor=coder,
    )
    assert listed.success is True
    names = {entry["name"] for entry in listed.output["entries"]}
    assert {"app.py", "test_app.py"} <= names

    git_status = await executor.invoke(
        tool_id="git",
        action="status",
        arguments={"repo_path": "."},
        context=ctx_for("coder"),
        actor=coder,
    )
    assert git_status.success is True
    assert "main" in git_status.output["stdout"]

    # ------------------------------------------------------------------
    # Step 2: Agent modifies files (filesystem)
    # ------------------------------------------------------------------
    updated = await executor.invoke(
        tool_id="filesystem",
        action="update_file",
        arguments={"path": "app.py", "old_text": "hi {name}", "new_text": "hello {name}"},
        context=ctx_for("coder"),
        actor=coder,
    )
    assert updated.success is True
    assert "hello {name}" in (project_ws / "app.py").read_text(encoding="utf-8")

    # ------------------------------------------------------------------
    # Step 3: Agent executes commands & tests in sandboxed terminal
    # ------------------------------------------------------------------
    term_res = await executor.invoke(
        tool_id="terminal",
        action="exec",
        arguments={
            "command": "pytest -q test_app.py",
            "env": {"API_KEY": "sk-ant-workflowsecret1234567890"},
        },
        context=ctx_for("coder"),
        actor=coder,
    )
    assert term_res.success is True
    assert "2 passed" in term_res.output["stdout"]
    assert len(runtime.executed) == 1
    assert runtime.executed[0]["command"] == "pytest -q test_app.py"

    # ------------------------------------------------------------------
    # Step 4: Agent interacts with web page via BrowserTool (FakeBrowserBackend)
    # ------------------------------------------------------------------
    nav_res = await executor.invoke(
        tool_id="browser",
        action="navigate",
        arguments={"session_id": "wf-1", "url": "https://app.example.test/status"},
        context=ctx_for("coder"),
        actor=coder,
    )
    assert nav_res.success is True

    fill_res = await executor.invoke(
        tool_id="browser",
        action="fill",
        arguments={"session_id": "wf-1", "selector": "#name", "value": "Nexus"},
        context=ctx_for("coder"),
        actor=coder,
    )
    assert fill_res.success is True

    click_res = await executor.invoke(
        tool_id="browser",
        action="click",
        arguments={"session_id": "wf-1", "selector": "#save"},
        context=ctx_for("coder"),
        actor=coder,
    )
    assert click_res.success is True

    inspected_res = await executor.invoke(
        tool_id="browser",
        action="inspect",
        arguments={"session_id": "wf-1", "selector": "#greeting"},
        context=ctx_for("coder"),
        actor=coder,
    )
    assert inspected_res.output["data"]["content"] == "Welcome to Nexus Demo"

    shot_res = await executor.invoke(
        tool_id="browser",
        action="screenshot",
        arguments={"session_id": "wf-1", "filename": "wf-home.png"},
        context=ctx_for("coder"),
        actor=coder,
    )
    assert shot_res.success is True
    assert (project_ws / ".nexus" / "screenshots" / "wf-home.png").is_file()

    dl_res = await executor.invoke(
        tool_id="browser",
        action="download",
        arguments={
            "session_id": "wf-1",
            "url": "https://app.example.test/report.txt",
            "filename": "report.txt",
        },
        context=ctx_for("coder"),
        actor=coder,
    )
    assert dl_res.success is True
    assert (project_ws / "downloads" / "report.txt").read_bytes() == b"workflow-artifact-ok"

    # ------------------------------------------------------------------
    # Step 5: Out-of-scope / escalated actions blocked or require approval
    # ------------------------------------------------------------------
    # 5a. Planner (READ-only) cannot write files -> ToolPermissionDeniedError
    with pytest.raises(ToolPermissionDeniedError):
        await executor.invoke(
            tool_id="filesystem",
            action="create_file",
            arguments={
                "path": "unauthorized.txt",
                "content": "Bearer planner_leak_token_123456",
            },
            context=ctx_for("planner"),
            actor=planner,
        )

    # 5b. Coder lacks 'database' tool capability -> ToolPermissionDeniedError
    with pytest.raises(ToolPermissionDeniedError):
        await executor.invoke(
            tool_id="database",
            action="query_readonly",
            arguments={"sql": "SELECT 1", "dsn": "postgresql://u:secretpw@db:5432/app"},
            context=ctx_for("coder"),
            actor=coder,
        )

    # 5c. Sensitive action (network_enabled=True) requires approval, then runs once
    sensitive_args = {
        "command": (
            "curl -H 'Authorization: Bearer workflow_jwt_secret_12345' "
            "https://app.example.test"
        ),
        "network_enabled": True,
    }
    with pytest.raises(ToolApprovalRequiredError) as approval_exc:
        await executor.invoke(
            tool_id="terminal",
            action="exec",
            arguments=sensitive_args,
            context=ctx_for("coder"),
            actor=coder,
        )
    approval_id = approval_exc.value.approval_id
    assert approval_id

    approved_rec = await approvals.approve(approval_id)
    assert approved_rec is not None and approved_rec.status == "approved"

    approved_exec = await executor.invoke(
        tool_id="terminal",
        action="exec",
        arguments=sensitive_args,
        context=ctx_for("coder", approval_id=approval_id),
        actor=coder,
    )
    assert approved_exec.success is True

    # Replay of consumed approval fails closed
    with pytest.raises(ToolPermissionDeniedError):
        await executor.invoke(
            tool_id="terminal",
            action="exec",
            arguments=sensitive_args,
            context=ctx_for("coder", approval_id=approval_id),
            actor=coder,
        )

    # ------------------------------------------------------------------
    # Step 6: Concurrent two-agent Git worktree isolation on same repo
    # ------------------------------------------------------------------
    wt_a, wt_b = await asyncio.gather(
        executor.invoke(
            tool_id="git",
            action="worktree_create",
            arguments={"repo_path": ".", "branch_name": "agent-a-feat", "agent_id": "coder"},
            context=ctx_for("coder"),
            actor=coder,
        ),
        executor.invoke(
            tool_id="git",
            action="worktree_create",
            arguments={"repo_path": ".", "branch_name": "agent-b-feat", "agent_id": "engineer-b"},
            context=ctx_for("engineer-b"),
            actor=engineer_b,
        ),
    )
    wt_a_rel = wt_a.output["worktree_path"]
    wt_b_rel = wt_b.output["worktree_path"]
    assert wt_a_rel != wt_b_rel

    await asyncio.gather(
        executor.invoke(
            tool_id="filesystem",
            action="create_file",
            arguments={"path": f"{wt_a_rel}/feature_a.py", "content": "AGENT = 'coder'\n"},
            context=ctx_for("coder"),
            actor=coder,
        ),
        executor.invoke(
            tool_id="filesystem",
            action="create_file",
            arguments={"path": f"{wt_b_rel}/feature_b.py", "content": "AGENT = 'engineer-b'\n"},
            context=ctx_for("engineer-b"),
            actor=engineer_b,
        ),
    )

    commit_a, commit_b = await asyncio.gather(
        executor.invoke(
            tool_id="git",
            action="commit",
            arguments={"worktree_path": wt_a_rel, "message": "coder isolated commit"},
            context=ctx_for("coder"),
            actor=coder,
        ),
        executor.invoke(
            tool_id="git",
            action="commit",
            arguments={"worktree_path": wt_b_rel, "message": "engineer-b isolated commit"},
            context=ctx_for("engineer-b"),
            actor=engineer_b,
        ),
    )
    assert commit_a.success is True
    assert commit_b.success is True
    assert (project_ws / wt_a_rel / "feature_a.py").is_file()
    assert not (project_ws / wt_a_rel / "feature_b.py").exists()
    assert (project_ws / wt_b_rel / "feature_b.py").is_file()
    assert not (project_ws / wt_b_rel / "feature_a.py").exists()

    # ------------------------------------------------------------------
    # Step 7: Complete ExecutionHistoryStore records with strict redaction
    # ------------------------------------------------------------------
    records = await history.list_records(limit=100)
    # 1(list)+1(status)+1(update)+1(term)+6(browser)+3(denied)+1(wait)+1(ok)+6(wt) = 21
    assert len(records) == 21
    decisions = {rec.permission_decision for rec in records}
    assert decisions == {
        PermissionOutcome.ALLOW,
        PermissionOutcome.DENY,
        PermissionOutcome.REQUIRE_APPROVAL,
    }
    statuses = {rec.status for rec in records}
    assert {"completed", "denied", "waiting_approval"} <= statuses

    for rec in records:
        assert rec.invocation_id
        assert rec.calling_agent in {"coder", "planner", "engineer-b"}
        assert rec.tool_id
        assert rec.action
        assert rec.started_at is not None
        serialized = f"{rec.sanitized_input!r} {rec.output_summary!r} {rec.error!r}"
        assert "sk-ant-workflowsecret1234567890" not in serialized
        assert "planner_leak_token_123456" not in serialized
        assert "secretpw" not in serialized
        assert "workflow_jwt_secret_12345" not in serialized

    # Verify sandbox sessions are cleanly destroyable at end of workflow.
    for s in list(sandbox_mgr.list_sessions()):
        await sandbox_mgr.destroy_session(s.session_id)
    assert sandbox_mgr.list_sessions() == []
