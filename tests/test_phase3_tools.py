"""Comprehensive unit tests for Milestone M3 (packages/tools/)."""

from __future__ import annotations

import os
import stat
import sys
import types
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from packages.contracts import PermissionOutcome
from packages.sandbox.exceptions import SandboxSessionNotFoundError
from packages.sandbox.manager import SandboxManager
from packages.sandbox.models import RootlessStatus
from packages.sandbox.runtime import ExecOutput
from packages.tools import (
    ALL_TOOL_IDS,
    BrowserTool,
    DatabaseTool,
    DockerTool,
    FakeBrowserBackend,
    FilesystemTool,
    GitHubTool,
    GitTool,
    InMemoryApprovalStore,
    InMemoryExecutionHistoryStore,
    LocalSafeGitRunner,
    PermissionLevel,
    PermissionManager,
    PermissionPolicyRule,
    PlaywrightBrowserBackend,
    SandboxGitRunner,
    TerminalTool,
    ToolAdapterNotConfiguredError,
    ToolApprovalRequiredError,
    ToolExecutionContext,
    ToolExecutionError,
    ToolExecutor,
    ToolPathEscapeError,
    ToolPermissionDeniedError,
    ToolSpec,
    ToolTimeoutError,
    ToolValidationError,
    WebResearchTool,
    build_default_agent_profiles,
    compute_arguments_hash,
    create_default_registry,
    derive_max_permission_level,
    human_principal_profile,
    redact_secrets,
    resolve_workspace_path,
    validate_browser_url,
    validate_git_remote_url,
)

# ---------------------------------------------------------------------------
# Helpers & Fakes
# ---------------------------------------------------------------------------


@dataclass
class _FakeSession:
    session_id: str
    container_id: str = "cid-123"
    container_name: str = "nexus-sbx-123"
    project_id: str = "proj-1"
    agent_id: str | None = "coder"
    state: str = "running"
    rootless: bool = False


@dataclass
class _FakeCmdResult:
    session_id: str
    command: str
    exit_code: int = 0
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    duration_ms: int = 5
    truncated: bool = False


class _FakeInteractiveShell:
    def __init__(self) -> None:
        self.written: list[str | bytes] = []
        self.resizes: list[tuple[int, int]] = []
        self.terminated = False

    async def write_stdin(self, data: str | bytes) -> None:
        self.written.append(data)

    async def resize(self, cols: int, rows: int) -> None:
        self.resizes.append((cols, rows))

    async def terminate(self, force: bool = False) -> int:
        self.terminated = True
        return 0


class _MockSandboxManager:
    def __init__(self) -> None:
        self.sessions: dict[str, _FakeSession] = {}
        self.configs: list[Any] = []
        self.exec_calls: list[dict[str, Any]] = []
        self.shells: dict[str, _FakeInteractiveShell] = {}
        self.destroyed: list[str] = []
        self.next_result: _FakeCmdResult | None = None
        self.raise_on_exec: Exception | None = None

    async def create_session(self, config: Any) -> _FakeSession:
        self.configs.append(config)
        sid = f"sbx-{len(self.sessions) + 1}"
        sess = _FakeSession(
            session_id=sid,
            project_id=getattr(config, "project_id", "default"),
            agent_id=getattr(config, "agent_id", None),
        )
        self.sessions[sid] = sess
        return sess

    async def exec_command(
        self,
        session_id: str,
        command: str,
        *,
        timeout_seconds: int | None = None,
        env: dict[str, str] | None = None,
        workdir: str | None = None,
    ) -> _FakeCmdResult:
        self.exec_calls.append(
            {
                "session_id": session_id,
                "command": command,
                "timeout_seconds": timeout_seconds,
                "env": env,
                "workdir": workdir,
            }
        )
        if self.raise_on_exec is not None:
            raise self.raise_on_exec
        if self.next_result is not None:
            return self.next_result
        return _FakeCmdResult(session_id=session_id, command=command, stdout=f"ran:{command}")

    async def open_interactive_shell(
        self,
        session_id: str,
        *,
        cols: int = 80,
        rows: int = 24,
        command: list[str] | None = None,
    ) -> _FakeInteractiveShell:
        shell = _FakeInteractiveShell()
        self.shells[session_id] = shell
        return shell

    async def destroy_session(self, session_id: str) -> None:
        self.destroyed.append(session_id)
        self.sessions.pop(session_id, None)


class _DummyAdapter:
    async def execute_action(self, action: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "echo_action": action, "args": arguments}


def _ctx(
    workspace: Path,
    *,
    agent_id: str = "coder",
    project_id: str = "proj-test",
    approval_id: str | None = None,
    timeout_seconds: int | None = None,
) -> ToolExecutionContext:
    return ToolExecutionContext(
        agent_id=agent_id,
        project_id=project_id,
        workspace_root=workspace,
        approval_id=approval_id,
        timeout_seconds=timeout_seconds,
    )


def _can_create_symlink(tmp_path: Path) -> bool:
    probe_target = tmp_path / "_symlink_probe_target"
    probe_link = tmp_path / "_symlink_probe_link"
    probe_target.write_text("x", encoding="utf-8")
    try:
        os.symlink(probe_target, probe_link)
        probe_link.unlink()
        probe_target.unlink()
        return True
    except OSError:
        probe_target.unlink(missing_ok=True)
        return False


# ---------------------------------------------------------------------------
# 1. Registry, Backward-Compatible ToolSpec & Adapter Stubs
# ---------------------------------------------------------------------------


def test_tool_spec_backward_compatibility() -> None:
    spec_pos = ToolSpec("echo", "Echo tool", lambda x: x)
    spec_kw = ToolSpec(name="ping", description="Ping tool")
    assert spec_pos.name == "echo"
    assert spec_pos.handler is not None
    assert spec_pos.handler("ok") == "ok"
    assert spec_kw.handler is None


def test_default_registry_contains_all_eight_tools_with_nine_attributes() -> None:
    registry = create_default_registry(
        sandbox_manager=_MockSandboxManager(),
        browser_backend=FakeBrowserBackend(),
    )
    defs = registry.list_definitions()
    assert {d.identifier for d in defs} == set(ALL_TOOL_IDS)
    for d in defs:
        assert d.identifier
        assert d.description
        assert isinstance(d.input_schema, dict) and d.input_schema
        assert isinstance(d.output_schema, dict) and d.output_schema
        assert isinstance(d.permission_requirements, PermissionLevel)
        assert d.execution_environment is not None
        assert 1 <= d.timeout_seconds <= 600
        assert d.error_handling is not None
        assert d.approval_requirements is not None


@pytest.mark.asyncio
async def test_adapter_stubs_raise_when_unconfigured_and_work_when_configured(
    tmp_path: Path,
) -> None:
    github = GitHubTool()
    database = DatabaseTool()
    research = WebResearchTool()

    with pytest.raises(ToolAdapterNotConfiguredError) as gh_exc:
        await github.execute(
            "get_issue",
            {"owner": "acme", "repo": "app", "issue_number": 1},
            _ctx(tmp_path),
        )
    assert gh_exc.value.tool_id == "github"
    assert gh_exc.value.adapter_interface == "GitHubAdapter"

    with pytest.raises(ToolAdapterNotConfiguredError) as db_exc:
        await database.execute("query_readonly", {"sql": "SELECT 1"}, _ctx(tmp_path))
    assert db_exc.value.adapter_interface == "DatabaseAdapter"

    with pytest.raises(ToolAdapterNotConfiguredError) as web_exc:
        await research.execute("search", {"query": "nexus os"}, _ctx(tmp_path))
    assert web_exc.value.adapter_interface == "WebResearchAdapter"

    # SSRF validation still applies on WebResearchTool.fetch_page before adapter call
    with pytest.raises(ToolValidationError):
        await research.execute(
            "fetch_page", {"url": "http://169.254.169.254/latest/meta-data"}, _ctx(tmp_path)
        )

    adapter = _DummyAdapter()
    configured_gh = GitHubTool(adapter=adapter)
    res = await configured_gh.execute(
        "get_pr", {"owner": "acme", "repo": "app", "pr_number": 7}, _ctx(tmp_path)
    )
    assert res.success is True
    assert res.output["data"]["echo_action"] == "get_pr"


# ---------------------------------------------------------------------------
# 2. Secret Redaction & Execution History
# ---------------------------------------------------------------------------


def test_secret_redaction_covers_keys_and_patterns() -> None:
    payload = {
        "api_key": "raw-secret-val",
        "nested": {
            "db_password": "super-password",
            "authorization": "Bearer abcdefghijklmnop",
            "dsn": "postgresql://admin:mysecretpass@db.internal:5432/nexus",
        },
        "message": (
            "Use sk-ant-1234567890abcdef1234 or ghp_1234567890abcdefghij "
            "with Bearer tok_1234567890abcd and password=hunter2 "
            "and postgres://u:p123@localhost:5432/db\n"
            "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA\n-----END RSA PRIVATE KEY-----"
        ),
    }
    redacted = redact_secrets(payload)
    assert redacted["api_key"] == "[REDACTED]"
    assert redacted["nested"]["db_password"] == "[REDACTED]"
    assert redacted["nested"]["authorization"] == "[REDACTED]"
    assert redacted["nested"]["dsn"] == "[REDACTED]"
    msg = redacted["message"]
    assert "sk-ant-" not in msg
    assert "ghp_" not in msg
    assert "tok_1234567890abcd" not in msg
    assert "hunter2" not in msg
    assert "p123" not in msg
    assert "MIIEowIBAAKCAQEA" not in msg
    assert "postgres://u:[REDACTED]@localhost:5432/db" in msg


@pytest.mark.asyncio
async def test_execution_history_records_all_outcomes_with_redaction(tmp_path: Path) -> None:
    history = InMemoryExecutionHistoryStore()
    approvals = InMemoryApprovalStore()
    pm = PermissionManager(approval_store=approvals)
    registry = create_default_registry(sandbox_manager=_MockSandboxManager())
    executor = ToolExecutor(registry, pm, history)
    profiles = build_default_agent_profiles()

    # 1. Allowed invocation
    res = await executor.invoke(
        tool_id="filesystem",
        action="create_file",
        arguments={"path": "notes.txt", "content": "Bearer secret_token_123456"},
        context=_ctx(tmp_path, agent_id="coder"),
        actor=profiles["coder"],
    )
    assert res.success is True

    # 2. Denied invocation (planner lacks write)
    with pytest.raises(ToolPermissionDeniedError):
        await executor.invoke(
            tool_id="filesystem",
            action="create_file",
            arguments={"path": "blocked.txt", "content": "sk-1234567890abcdef1234"},
            context=_ctx(tmp_path, agent_id="planner"),
            actor=profiles["planner"],
        )

    # 3. Waiting approval invocation (coder terminal with network_enabled=True)
    with pytest.raises(ToolApprovalRequiredError):
        await executor.invoke(
            tool_id="terminal",
            action="exec",
            arguments={"command": "curl https://example.com", "network_enabled": True},
            context=_ctx(tmp_path, agent_id="coder"),
            actor=profiles["coder"],
        )

    records = await history.list_records(limit=10)
    assert len(records) == 3
    statuses = {r.status for r in records}
    assert statuses == {"completed", "denied", "waiting_approval"}
    for rec in records:
        serialized = str(rec.sanitized_input)
        assert "secret_token_123456" not in serialized
        assert "sk-1234567890abcdef1234" not in serialized


# ---------------------------------------------------------------------------
# 3. Permission Manager, Human Principal & Single-Use Approval Binding
# ---------------------------------------------------------------------------


def test_permission_level_ordering_and_role_derivation() -> None:
    assert PermissionLevel.READ < PermissionLevel.WORKSPACE_WRITE < PermissionLevel.SENSITIVE
    assert derive_max_permission_level("ceo", "orchestrator") == PermissionLevel.SENSITIVE
    assert derive_max_permission_level("coder", "engineer") == PermissionLevel.WORKSPACE_WRITE
    assert derive_max_permission_level("planner", "planner") == PermissionLevel.READ
    assert (
        derive_max_permission_level(
            "planner", "planner", {"max_permission_level": "workspace_write"}
        )
        == PermissionLevel.WORKSPACE_WRITE
    )

    owner = human_principal_profile(role="owner", is_superuser=True)
    assert owner.agent_id == "human-operator"
    assert owner.max_permission_level == PermissionLevel.WORKSPACE_WRITE

    viewer = human_principal_profile(role="Read Only", is_superuser=False)
    assert viewer.agent_id == "user-read-only"
    assert viewer.max_permission_level == PermissionLevel.READ


@pytest.mark.asyncio
async def test_permission_manager_fail_closed_and_single_use_approval_binding(
    tmp_path: Path,
) -> None:
    approvals = InMemoryApprovalStore()
    pm = PermissionManager(approval_store=approvals)
    registry = create_default_registry(sandbox_manager=_MockSandboxManager())
    executor = ToolExecutor(registry, pm, InMemoryExecutionHistoryStore())
    profiles = build_default_agent_profiles()

    # Unknown actor -> DENY
    eval_unknown = await pm.evaluate(
        actor=None,
        tool_def=registry.get_definition("filesystem"),
        action="read_file",
        arguments={"path": "a.txt"},
    )
    assert eval_unknown.outcome == PermissionOutcome.DENY

    # Disabled actor -> DENY
    disabled = profiles["coder"].model_copy(update={"is_enabled": False})
    eval_disabled = await pm.evaluate(
        actor=disabled,
        tool_def=registry.get_definition("filesystem"),
        action="read_file",
        arguments={"path": "a.txt"},
    )
    assert eval_disabled.outcome == PermissionOutcome.DENY

    # Policy DENY overrides ALLOW
    policies = [
        PermissionPolicyRule(
            policy_id="p-allow",
            actor_pattern="coder",
            tool_id="terminal",
            action_pattern="exec",
            decision=PermissionOutcome.ALLOW,
            priority=10,
        ),
        PermissionPolicyRule(
            policy_id="p-deny",
            actor_pattern="coder",
            tool_id="terminal",
            action_pattern="exec",
            decision=PermissionOutcome.DENY,
            priority=20,
        ),
    ]
    eval_policy = await pm.evaluate(
        actor=profiles["coder"],
        tool_def=registry.get_definition("terminal"),
        action="exec",
        arguments={"command": "ls"},
        policies=policies,
    )
    assert eval_policy.outcome == PermissionOutcome.DENY

    # Approval workflow: request -> approve -> execute once -> replay denied
    args = {"command": "pip list", "network_enabled": True}
    with pytest.raises(ToolApprovalRequiredError) as exc_info:
        await executor.invoke(
            tool_id="terminal",
            action="exec",
            arguments=args,
            context=_ctx(tmp_path, agent_id="coder"),
            actor=profiles["coder"],
        )
    approval_id = exc_info.value.approval_id
    assert exc_info.value.arguments_hash == compute_arguments_hash(args)

    # Mismatched arguments rejected even if approved
    await approvals.approve(approval_id)
    with pytest.raises(ToolPermissionDeniedError):
        await executor.invoke(
            tool_id="terminal",
            action="exec",
            arguments={"command": "rm -rf /", "network_enabled": True},
            context=_ctx(tmp_path, agent_id="coder", approval_id=approval_id),
            actor=profiles["coder"],
        )

    # Exact matching arguments succeed and consume the approval
    result = await executor.invoke(
        tool_id="terminal",
        action="exec",
        arguments=args,
        context=_ctx(tmp_path, agent_id="coder", approval_id=approval_id),
        actor=profiles["coder"],
    )
    assert result.success is True

    # Replay of consumed approval_id MUST fail closed
    with pytest.raises(ToolPermissionDeniedError):
        await executor.invoke(
            tool_id="terminal",
            action="exec",
            arguments=args,
            context=_ctx(tmp_path, agent_id="coder", approval_id=approval_id),
            actor=profiles["coder"],
        )

    # Expired approval rejected
    expired_rec = await approvals.create_pending(
        agent_id="coder",
        tool_id="terminal",
        action="exec",
        resource="terminal:exec:echo hi",
        arguments_hash=compute_arguments_hash({"command": "echo hi", "network_enabled": True}),
        sanitized_input={"command": "echo hi"},
        reason="test",
        expires_at=datetime.now(UTC) - timedelta(seconds=10),
    )
    await approvals.approve(expired_rec.approval_id)
    assert await approvals.consume(expired_rec.approval_id) is None


# ---------------------------------------------------------------------------
# 4. FilesystemTool (All 9 Ops + Path Traversal & Symlink Escape Defense)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_filesystem_all_nine_operations(tmp_path: Path) -> None:
    fs = FilesystemTool()
    ctx = _ctx(tmp_path)

    # 1. generate_structure
    gen = await fs.execute(
        "generate_structure",
        {
            "tree": {"src": {"app.py": "print('hello')\nprint('world')\n"}, "README.md": "# App"},
            "base_path": ".",
        },
        ctx,
    )
    assert gen.success is True

    # 2. list_dir
    listed = await fs.execute("list_dir", {"path": ".", "recursive": True}, ctx)
    paths = {entry["path"] for entry in listed.output["entries"]}
    assert {"src", "src/app.py", "README.md"} <= paths

    # 3. read_file
    read = await fs.execute("read_file", {"path": "src/app.py", "offset": 1, "limit_lines": 1}, ctx)
    assert read.output["content"] == "print('world')\n"

    # 4. create_file
    created = await fs.execute(
        "create_file", {"path": "docs/guide.md", "content": "v1 guide"}, ctx
    )
    assert created.output["bytes_written"] == 8

    # 5. update_file
    await fs.execute(
        "update_file",
        {"path": "docs/guide.md", "old_text": "v1", "new_text": "v2"},
        ctx,
    )
    updated_read = await fs.execute("read_file", {"path": "docs/guide.md"}, ctx)
    assert updated_read.output["content"] == "v2 guide"

    # 6. search_files
    found = await fs.execute(
        "search_files", {"pattern": "*.md", "content_query": "v2 guide"}, ctx
    )
    assert [m["path"] for m in found.output["matches"]] == ["docs/guide.md"]

    # 7. copy_path
    await fs.execute("copy_path", {"source": "docs/guide.md", "destination": "docs/copy.md"}, ctx)
    assert (tmp_path / "docs" / "copy.md").read_text(encoding="utf-8") == "v2 guide"

    # 8. move_path
    await fs.execute("move_path", {"source": "docs/copy.md", "destination": "docs/moved.md"}, ctx)
    assert not (tmp_path / "docs" / "copy.md").exists()
    assert (tmp_path / "docs" / "moved.md").exists()

    # 9. delete_file
    await fs.execute("delete_file", {"path": "docs", "recursive": True}, ctx)
    assert not (tmp_path / "docs").exists()


@pytest.mark.asyncio
async def test_filesystem_rejects_traversal_ads_unc_hooks_and_descendant_copy(
    tmp_path: Path,
) -> None:
    fs = FilesystemTool()
    ctx = _ctx(tmp_path)
    outside = tmp_path.parent / "outside_secret.txt"
    outside.write_text("secret", encoding="utf-8")

    bad_paths = [
        "../outside_secret.txt",
        "sub/../../outside_secret.txt",
        "foo\x00.txt",
        "~/secret.txt",
        "~",
        "\\\\server\\share\\file.txt",
        "//server/share/file.txt",
        "C:relative.txt",
        "file.txt:Zone.Identifier",
        str(outside),
        "/etc/passwd",
    ]
    for bad in bad_paths:
        with pytest.raises(ToolPathEscapeError):
            resolve_workspace_path(tmp_path, bad)

    # .git/hooks write rejected
    with pytest.raises(ToolPathEscapeError):
        await fs.execute(
            "create_file",
            {"path": ".git/hooks/pre-commit", "content": "#!/bin/sh\nexit 1"},
            ctx,
        )

    # Deleting workspace root '.' rejected
    with pytest.raises(ToolPathEscapeError):
        await fs.execute("delete_file", {"path": ".", "recursive": True}, ctx)

    # Copying/moving directory into its own descendant rejected
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text("x=1", encoding="utf-8")
    with pytest.raises(ToolValidationError):
        await fs.execute("copy_path", {"source": "pkg", "destination": "pkg/sub/pkg"}, ctx)
    with pytest.raises(ToolValidationError):
        await fs.execute("move_path", {"source": "pkg", "destination": "pkg/sub/pkg"}, ctx)


@pytest.mark.asyncio
async def test_filesystem_symlink_escape_and_nonexistent_intermediate_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "workspace"
    outside_dir = tmp_path / "outside"
    ws.mkdir()
    outside_dir.mkdir()
    (outside_dir / "secret.txt").write_text("top-secret", encoding="utf-8")
    fs = FilesystemTool()
    ctx = _ctx(ws)

    if _can_create_symlink(tmp_path):
        os.symlink(outside_dir, ws / "escape_dir")
        os.symlink(outside_dir / "secret.txt", ws / "escape_file")

        with pytest.raises(ToolPathEscapeError):
            await fs.execute("read_file", {"path": "escape_file"}, ctx)

        # Non-existent target beneath symlinked parent directory MUST fail before creating dirs
        with pytest.raises(ToolPathEscapeError):
            await fs.execute(
                "create_file",
                {"path": "escape_dir/newdir/pwn.txt", "content": "nope"},
                ctx,
            )
        assert not (outside_dir / "newdir").exists()

        # list_dir & search_files must skip symlink entries
        listed = await fs.execute("list_dir", {"path": ".", "recursive": True}, ctx)
        assert listed.output["entries"] == []
        searched = await fs.execute("search_files", {"pattern": "*"}, ctx)
        assert searched.output["matches"] == []

        # delete_file rejects symlink pointing outside root
        with pytest.raises(ToolPathEscapeError):
            await fs.execute("delete_file", {"path": "escape_file"}, ctx)
    else:
        # Simulated symlink check when OS privilege blocks os.symlink
        escape_prefix = Path(os.path.realpath(ws)) / "escape_dir"
        monkeypatch.setattr(os.path, "islink", lambda p: Path(p) == escape_prefix)
        monkeypatch.setattr(
            os.path,
            "realpath",
            lambda p: str(outside_dir) if Path(p) == escape_prefix else os.path.abspath(p),
        )
        with pytest.raises(ToolPathEscapeError):
            resolve_workspace_path(ws, "escape_dir/newdir/pwn.txt")


# ---------------------------------------------------------------------------
# 5. TerminalTool & DockerTool
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_terminal_and_docker_tools_delegate_to_sandbox_manager(tmp_path: Path) -> None:
    mgr = _MockSandboxManager()
    term = TerminalTool(sandbox_manager=mgr)
    docker = DockerTool(sandbox_manager=mgr)
    ctx = _ctx(tmp_path)

    exec_res = await term.execute("exec", {"command": "pytest -q"}, ctx)
    assert exec_res.success is True
    assert mgr.exec_calls[0]["command"] == "pytest -q"

    open_res = await term.execute("open_session", {"cols": 100, "rows": 40}, ctx)
    sid = open_res.output["session_id"]
    await term.execute("send_input", {"session_id": sid, "data": "ls\n"}, ctx)
    await term.execute("resize", {"session_id": sid, "cols": 120, "rows": 50}, ctx)
    assert mgr.shells[sid].written == ["ls\n"]
    assert mgr.shells[sid].resizes == [(120, 50)]
    await term.execute("close_session", {"session_id": sid}, ctx)
    assert mgr.shells[sid].terminated is True
    assert sid in mgr.destroyed

    # DockerTool lifecycle
    created = await docker.execute("create_sandbox", {"image": "python:3.11-slim"}, ctx)
    dsid = created.output["session_id"]
    await docker.execute("exec_in_sandbox", {"session_id": dsid, "command": "python -V"}, ctx)
    inspected = await docker.execute("inspect_sandbox", {"session_id": dsid}, ctx)
    assert inspected.output["session"]["session_id"] == dsid
    listed = await docker.execute("list_sandboxes", {}, ctx)
    assert len(listed.output["sessions"]) == 1
    await docker.execute("destroy_sandbox", {"session_id": dsid}, ctx)
    assert dsid in mgr.destroyed

    # Missing SandboxManager fails closed (never runs on host)
    unwired_term = TerminalTool(sandbox_manager=None)
    with pytest.raises(ToolExecutionError):
        await unwired_term.execute("exec", {"command": "whoami"}, ctx)

    # SandboxTimeoutError maps to ToolTimeoutError
    class _SandboxTimeoutError(Exception):
        pass

    _SandboxTimeoutError.__name__ = "SandboxTimeoutError"
    mgr.raise_on_exec = _SandboxTimeoutError("timed out")
    with pytest.raises(ToolTimeoutError):
        await term.execute("exec", {"command": "sleep 999"}, ctx)


# ---------------------------------------------------------------------------
# 6. GitTool (All 11 Ops, Concurrent Agent Worktree Isolation & Safety)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_git_tool_operations_and_concurrent_agent_worktree_isolation(
    tmp_path: Path,
) -> None:
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    runner = LocalSafeGitRunner()
    git = GitTool(runner=runner)
    ctx = _ctx(tmp_path)

    # Initialize local git repo
    init_res = await runner.run(["init", "-b", "main"], cwd=repo_dir, workspace_root=tmp_path)
    assert init_res.exit_code == 0

    (repo_dir / "app.py").write_text("x = 1\n", encoding="utf-8")
    commit1 = await git.execute(
        "commit",
        {"repo_path": "repo", "message": "initial commit"},
        ctx,
    )
    assert commit1.success is True

    # Status & branch creation / switching
    st = await git.execute("status", {"repo_path": "repo"}, ctx)
    assert st.success is True
    await git.execute("create_branch", {"repo_path": "repo", "branch_name": "dev"}, ctx)
    await git.execute("switch_branch", {"repo_path": "repo", "branch_name": "main"}, ctx)

    # Concurrent two-agent worktree isolation on the same repo
    wt1 = await git.execute(
        "worktree_create",
        {"repo_path": "repo", "branch_name": "feat-a", "agent_id": "coder"},
        ctx,
    )
    wt2 = await git.execute(
        "worktree_create",
        {"repo_path": "repo", "branch_name": "feat-b", "agent_id": "debugger"},
        ctx,
    )
    wt1_rel = wt1.output["worktree_path"]
    wt2_rel = wt2.output["worktree_path"]
    assert wt1_rel != wt2_rel

    (tmp_path / wt1_rel / "agent_a.txt").write_text("from coder\n", encoding="utf-8")
    (tmp_path / wt2_rel / "agent_b.txt").write_text("from debugger\n", encoding="utf-8")
    c1 = await git.execute("commit", {"worktree_path": wt1_rel, "message": "coder commit"}, ctx)
    c2 = await git.execute("commit", {"worktree_path": wt2_rel, "message": "debugger commit"}, ctx)
    assert c1.success
    assert c2.success

    # Verify worktrees stayed isolated
    assert not (tmp_path / wt1_rel / "agent_b.txt").exists()
    assert not (tmp_path / wt2_rel / "agent_a.txt").exists()

    wt_list = await git.execute("worktree_list", {"repo_path": "repo"}, ctx)
    assert len(wt_list.output["worktrees"]) >= 3

    # Diff & generate_patch
    (tmp_path / wt1_rel / "app.py").write_text("x = 2\n", encoding="utf-8")
    diff_res = await git.execute("diff", {"worktree_path": wt1_rel}, ctx)
    assert "+x = 2" in diff_res.output["stdout"]

    patch_res = await git.execute(
        "generate_patch",
        {"worktree_path": wt1_rel, "patch_path": "patches/fix.patch"},
        ctx,
    )
    assert patch_res.success is True
    assert "+x = 2" in (tmp_path / "patches" / "fix.patch").read_text(encoding="utf-8")

    # Revert path modification, and revert latest commit with --no-edit
    await git.execute("revert", {"worktree_path": wt1_rel, "paths": ["app.py"]}, ctx)
    reverted_text = (tmp_path / wt1_rel / "app.py").read_text(encoding="utf-8")
    assert reverted_text.replace("\r\n", "\n") == "x = 1\n"
    rev_commit = await git.execute("revert", {"worktree_path": wt1_rel, "commit_ref": "HEAD"}, ctx)
    assert rev_commit.success is True

    # Remove worktree
    rm_res = await git.execute(
        "worktree_remove", {"repo_path": "repo", "worktree_path": wt2_rel}, ctx
    )
    assert rm_res.success is True


@pytest.mark.asyncio
async def test_git_safety_flag_injection_url_credentials_and_sandbox_runner(
    tmp_path: Path,
) -> None:
    git = GitTool(runner=LocalSafeGitRunner())
    ctx = _ctx(tmp_path)

    with pytest.raises(ToolValidationError):
        await git.execute(
            "create_branch", {"repo_path": ".", "branch_name": "--orphan=pwn"}, ctx
        )

    with pytest.raises(ToolValidationError):
        validate_git_remote_url("ext::sh -c id", workspace_root=tmp_path)

    with pytest.raises(ToolValidationError):
        validate_git_remote_url("file:///etc/passwd", workspace_root=tmp_path)

    with pytest.raises(ToolValidationError) as cred_exc:
        validate_git_remote_url(
            "https://alice:ghp_1234567890abcdefghij@github.com/acme/repo.git",
            workspace_root=tmp_path,
        )
    assert "ghp_1234567890abcdefghij" not in str(cred_exc.value)

    # SandboxGitRunner delegates to SandboxManager with hooks & file protocol disabled
    mgr = _MockSandboxManager()
    sbx_runner = SandboxGitRunner(mgr)
    res = await sbx_runner.run(
        ["status", "--short"],
        cwd=tmp_path,
        workspace_root=tmp_path,
        project_id="proj-1",
        agent_id="coder",
    )
    assert res.exit_code == 0
    cmd = mgr.exec_calls[0]["command"]
    assert "core.hooksPath=/dev/null" in cmd
    assert "protocol.file.allow=never" in cmd

    # Isolated clone places repo under .nexus/clones/<agent_id>/...
    isolated_git = GitTool(runner=sbx_runner)
    clone_res = await isolated_git.execute(
        "clone",
        {
            "repo_url": "https://github.com/acme/demo.git",
            "isolated_for_agent": "coder",
            "branch": "main",
        },
        ctx,
    )
    assert clone_res.success is True
    assert clone_res.output["destination"] == ".nexus/clones/coder/demo"
    clone_cmd = mgr.exec_calls[-1]["command"]
    assert " -- https://github.com/acme/demo.git " in clone_cmd


# ---------------------------------------------------------------------------
# 7. BrowserTool (All 8 Ops, SSRF Defense & Jailed Downloads/Screenshots)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_browser_tool_workflows_ssrf_and_artifact_jails(tmp_path: Path) -> None:
    backend = FakeBrowserBackend()
    backend.register_page(
        "https://app.example.com/login",
        title="Login",
        text="Welcome to Nexus",
        selectors={"#email": "", "#submit": "Sign in"},
    )
    backend.register_download(
        "https://cdn.example.com/report.csv",
        data=b"id,status\n1,ok\n",
    )
    backend.register_download(
        "https://cdn.example.com/redirect-ssrf",
        data=b"secret",
        redirect_url="http://169.254.169.254/latest/meta-data",
    )
    backend.register_download(
        "https://cdn.example.com/too-big.bin",
        data=b"x" * 2048,
    )

    browser = BrowserTool(
        backend=backend,
        allowed_download_domains=["cdn.example.com"],
        max_download_bytes=1024,
    )
    ctx = _ctx(tmp_path)

    nav = await browser.execute(
        "navigate", {"session_id": "s1", "url": "https://app.example.com/login"}, ctx
    )
    assert nav.output["data"]["title"] == "Login"

    await browser.execute(
        "fill", {"session_id": "s1", "selector": "#email", "value": "u@example.com"}, ctx
    )
    await browser.execute("click", {"session_id": "s1", "selector": "#submit"}, ctx)
    inspected = await browser.execute("inspect", {"session_id": "s1", "selector": "#submit"}, ctx)
    assert inspected.output["data"]["found"] is True

    shot = await browser.execute("screenshot", {"session_id": "s1", "filename": "login.png"}, ctx)
    assert shot.output_reference == ".nexus/screenshots/login.png"
    assert (tmp_path / ".nexus" / "screenshots" / "login.png").exists()

    dl = await browser.execute(
        "download",
        {"session_id": "s1", "url": "https://cdn.example.com/report.csv", "filename": "report.csv"},
        ctx,
    )
    assert dl.output_reference == "downloads/report.csv"
    dl_text = (tmp_path / "downloads" / "report.csv").read_text(encoding="utf-8")
    assert dl_text == "id,status\n1,ok\n"

    # Rejects oversized download, path escape in filename, and SSRF redirect
    with pytest.raises(ToolValidationError):
        await browser.execute(
            "download",
            {
                "session_id": "s1",
                "url": "https://cdn.example.com/too-big.bin",
                "filename": "big.bin",
            },
            ctx,
        )
    with pytest.raises(ToolPathEscapeError):
        await browser.execute(
            "download",
            {
                "session_id": "s1",
                "url": "https://cdn.example.com/report.csv",
                "filename": "../pwn.csv",
            },
            ctx,
        )
    with pytest.raises(ToolValidationError):
        await browser.execute(
            "download",
            {
                "session_id": "s1",
                "url": "https://cdn.example.com/redirect-ssrf",
                "filename": "meta.txt",
            },
            ctx,
        )

    # run_tests
    tests_res = await browser.execute(
        "run_tests",
        {
            "session_id": "s1",
            "steps": [
                {"op": "goto", "url": "https://app.example.com/login"},
                {"op": "assert_text", "text": "Welcome to Nexus"},
                {"op": "assert_selector", "selector": "#submit"},
                {"op": "assert_url", "url": "app.example.com"},
            ],
        },
        ctx,
    )
    assert tests_res.success is True
    assert tests_res.output["data"]["passed"] == 4

    closed = await browser.execute("close_session", {"session_id": "s1"}, ctx)
    assert closed.output["data"]["closed"] is True


def test_validate_browser_url_blocks_ssrf_targets() -> None:
    blocked = [
        "file:///etc/passwd",
        "javascript:alert(1)",
        "data:text/html,hi",
        "http://127.0.0.1:8080/",
        "http://[::1]/",
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.5/",
        "http://192.168.1.1/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://localhost:3000/",
    ]
    for url in blocked:
        with pytest.raises(ToolValidationError):
            validate_browser_url(url)

    assert validate_browser_url("http://localhost:3000/", allow_localhost=True).startswith(
        "http://localhost"
    )
    assert validate_browser_url("https://docs.python.org/3/", allowed_domains=["python.org"])


@pytest.mark.asyncio
async def test_playwright_backend_route_interceptor_aborts_ssrf_redirect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import socket

    class _FakeRequest:
        def __init__(self, url: str) -> None:
            self.url = url

    class _FakeResponse:
        def __init__(self, status: int, headers: dict[str, str]) -> None:
            self.status = status
            self.headers = headers

    class _FakeRoute:
        def __init__(self, url: str, resp: _FakeResponse) -> None:
            self.request = _FakeRequest(url)
            self._resp = resp
            self.aborted = False
            self.fulfilled = False
            self.max_redirects_arg: int | None = None

        async def fetch(self, *, max_redirects: int = 20) -> _FakeResponse:
            self.max_redirects_arg = max_redirects
            return self._resp

        async def abort(self) -> None:
            self.aborted = True

        async def fulfill(self, *, response: Any) -> None:
            self.fulfilled = True

    class _FakePage:
        def __init__(self) -> None:
            self.handler: Any = None
            self.url = "https://example.com"

        async def route(self, pattern: str, handler: Any) -> None:
            self.handler = handler

    class _FakeContext:
        def __init__(self, page: _FakePage) -> None:
            self._page = page

        async def new_page(self) -> _FakePage:
            return self._page

    class _FakeBrowser:
        def __init__(self, page: _FakePage) -> None:
            self._ctx = _FakeContext(page)

        async def new_context(self, **kwargs: Any) -> _FakeContext:
            return self._ctx

    fake_page = _FakePage()

    class _FakeChromium:
        async def launch(self, **kwargs: Any) -> _FakeBrowser:
            return _FakeBrowser(fake_page)

    class _FakePW:
        chromium = _FakeChromium()

    class _FakePWStarter:
        async def start(self) -> _FakePW:
            return _FakePW()

    fake_async_api = types.ModuleType("playwright.async_api")
    fake_async_api.async_playwright = lambda: _FakePWStarter()  # type: ignore[attr-defined]
    fake_playwright_pkg = types.ModuleType("playwright")
    fake_playwright_pkg.async_api = fake_async_api  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "playwright", fake_playwright_pkg)
    monkeypatch.setitem(sys.modules, "playwright.async_api", fake_async_api)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *a, **kw: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    backend = PlaywrightBrowserBackend()
    await backend._ensure_page("s1")
    assert fake_page.handler is not None

    ssrf_route = _FakeRoute(
        "https://example.com/redir",
        _FakeResponse(302, {"location": "http://169.254.169.254/latest/meta-data"}),
    )
    await fake_page.handler(ssrf_route)
    assert ssrf_route.max_redirects_arg == 0
    assert ssrf_route.aborted is True
    assert ssrf_route.fulfilled is False

    ok_route = _FakeRoute(
        "https://example.com/ok",
        _FakeResponse(200, {}),
    )
    await fake_page.handler(ok_route)
    assert ok_route.max_redirects_arg == 0
    assert ok_route.aborted is False
    assert ok_route.fulfilled is True


# ---------------------------------------------------------------------------
# 8. Gate 2 Security & Reliability Hardening Regression Tests
# ---------------------------------------------------------------------------


def test_secret_redaction_extended_patterns() -> None:
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc123signatureXYZ"
    sample = (
        f"jwt={jwt} "
        "auth='Bearer YWJjZGVmZ2hpamsrLw==' "
        "db_password=supersecret "
        'openai_api_key="sk-proj-1234567890abcdef1234" '
        "pg=postgresql+asyncpg://app:pgpass@db.local:5432/app "
        "mg=mongodb+srv://user:mongopass@cluster.example.com/db "
        "rd=rediss://:redispass@cache.local:6379/0 "
        "tok=https://RAW_TOKEN_SECRET@github.com/acme/repo.git\n"
        "-----BEGIN OPENSSH PRIVATE KEY-----\n"
        "b3BlbnNzaC1rZXktdjE=\n"
        "-----END OPENSSH PRIVATE KEY-----"
    )
    redacted = redact_secrets(sample)
    for leaked in (
        "eyJhbGciOiJIUzI1NiJ9",
        "YWJjZGVmZ2hpamsrLw==",
        "supersecret",
        "sk-proj-1234567890abcdef1234",
        "pgpass",
        "mongopass",
        "redispass",
        "RAW_TOKEN_SECRET",
        "b3BlbnNzaC1rZXktdjE=",
    ):
        assert leaked not in redacted
    assert "rediss://:[REDACTED]@cache.local:6379/0" in redacted
    assert "https://[REDACTED]@github.com/acme/repo.git" in redacted


@pytest.mark.asyncio
async def test_permission_manager_tamper_binding_and_policy_precedence(
    tmp_path: Path,
) -> None:
    approvals = InMemoryApprovalStore()
    pm = PermissionManager(approval_store=approvals)
    registry = create_default_registry(sandbox_manager=_MockSandboxManager())
    executor = ToolExecutor(registry, pm, InMemoryExecutionHistoryStore())
    profiles = build_default_agent_profiles()

    # Changing a sensitive env token after approval MUST invalidate approval_id
    args_orig = {
        "command": "env",
        "network_enabled": True,
        "env": {"API_TOKEN": "token-alpha-123456"},
    }
    args_tampered = {
        "command": "env",
        "network_enabled": True,
        "env": {"API_TOKEN": "token-omega-999999"},
    }
    assert compute_arguments_hash(args_orig) != compute_arguments_hash(args_tampered)

    with pytest.raises(ToolApprovalRequiredError) as exc_info:
        await executor.invoke(
            tool_id="terminal",
            action="exec",
            arguments=args_orig,
            context=_ctx(tmp_path, agent_id="coder"),
            actor=profiles["coder"],
        )
    approval_id = exc_info.value.approval_id
    await approvals.approve(approval_id)

    with pytest.raises(ToolPermissionDeniedError):
        await executor.invoke(
            tool_id="terminal",
            action="exec",
            arguments=args_tampered,
            context=_ctx(tmp_path, agent_id="coder", approval_id=approval_id),
            actor=profiles["coder"],
        )

    # ALLOW policy must NOT override denied_tools, non-escalatable actor, or SENSITIVE gates
    denied_actor = profiles["coder"].model_copy(update={"denied_tools": ["terminal"]})
    allow_terminal = [
        PermissionPolicyRule(
            policy_id="allow-all-term",
            actor_pattern="coder",
            tool_id="terminal",
            action_pattern="*",
            decision=PermissionOutcome.ALLOW,
            priority=1,
        )
    ]
    eval_denied = await pm.evaluate(
        actor=denied_actor,
        tool_def=registry.get_definition("terminal"),
        action="exec",
        arguments={"command": "ls"},
        policies=allow_terminal,
    )
    assert eval_denied.outcome == PermissionOutcome.DENY

    no_escalate = profiles["planner"].model_copy(update={"escalate_via_approval": False})
    eval_no_esc = await pm.evaluate(
        actor=no_escalate,
        tool_def=registry.get_definition("terminal"),
        action="exec",
        arguments={"command": "ls"},
        policies=[
            PermissionPolicyRule(
                policy_id="allow-planner-term",
                actor_pattern="planner",
                tool_id="terminal",
                action_pattern="*",
                decision=PermissionOutcome.ALLOW,
                priority=1,
            )
        ],
    )
    assert eval_no_esc.outcome == PermissionOutcome.DENY

    eval_sensitive = await pm.evaluate(
        actor=profiles["coder"],
        tool_def=registry.get_definition("terminal"),
        action="exec",
        arguments={"command": "curl https://example.com", "network_enabled": True},
        required_level=PermissionLevel.SENSITIVE,
        policies=allow_terminal,
    )
    assert eval_sensitive.outcome == PermissionOutcome.REQUIRE_APPROVAL


@pytest.mark.asyncio
async def test_docker_and_terminal_with_real_sandbox_manager_and_project_isolation(
    tmp_path: Path,
) -> None:
    class _MockRuntime:
        def __init__(self) -> None:
            self.counter = 0
            self.removed: list[str] = []

        async def detect_environment(self) -> RootlessStatus:
            return RootlessStatus(rootless=False, docker_available=True)

        async def create_container(self, **kwargs: Any) -> str:
            self.counter += 1
            return f"cid-{self.counter}"

        async def exec_command(self, container_id: str, command: str, **kwargs: Any) -> ExecOutput:
            return ExecOutput(exit_code=0, stdout=f"ok:{command}", stderr="")

        async def open_interactive(self, container_id: str, **kwargs: Any) -> Any:
            return _FakeInteractiveShell()

        async def inspect_container(self, container_id: str) -> dict[str, Any]:
            return {"State": {"Running": True, "Status": "running"}}

        async def remove_container(self, container_id: str, *, force: bool = True) -> None:
            self.removed.append(container_id)

        async def list_managed_containers(self, **kwargs: Any) -> list[dict[str, Any]]:
            return []

    ws_a = tmp_path / "proj-a"
    ws_b = tmp_path / "proj-b"
    ws_a.mkdir()
    ws_b.mkdir()
    mgr = SandboxManager(workspaces_root=tmp_path, runtime=_MockRuntime())
    docker = DockerTool(sandbox_manager=mgr)
    term = TerminalTool(sandbox_manager=mgr)
    ctx_a = _ctx(ws_a, project_id="proj-a")
    ctx_b = _ctx(ws_b, project_id="proj-b")

    # Malformed cpus/memory_mb in resolve_required_level must not raise ValueError/TypeError
    assert (
        docker.resolve_required_level("create_sandbox", {"cpus": "bad", "memory_mb": None})
        == PermissionLevel.WORKSPACE_WRITE
    )

    created_a = await docker.execute("create_sandbox", {"image": "python:3.11-slim"}, ctx_a)
    sid_a = created_a.output["session_id"]

    # Sync get_session() and list_sessions() on real SandboxManager work without TypeError
    inspected_a = await docker.execute("inspect_sandbox", {"session_id": sid_a}, ctx_a)
    assert inspected_a.output["session"]["session_id"] == sid_a
    listed_a = await docker.execute("list_sandboxes", {}, ctx_a)
    assert [s["session_id"] for s in listed_a.output["sessions"]] == [sid_a]

    # Project B cannot see, exec, inspect, or destroy Project A's sandbox session
    listed_b = await docker.execute("list_sandboxes", {}, ctx_b)
    assert listed_b.output["sessions"] == []
    for bad_action, bad_args in (
        ("exec_in_sandbox", {"session_id": sid_a, "command": "id"}),
        ("inspect_sandbox", {"session_id": sid_a}),
        ("destroy_sandbox", {"session_id": sid_a}),
    ):
        with pytest.raises(ToolPermissionDeniedError):
            await docker.execute(bad_action, bad_args, ctx_b)

    # TerminalTool cross-project session_id rejection on exec, send_input, resize, close_session
    opened_a = await term.execute("open_session", {}, ctx_a)
    term_sid_a = opened_a.output["session_id"]
    for t_action, t_args in (
        ("exec", {"session_id": term_sid_a, "command": "ls"}),
        ("send_input", {"session_id": term_sid_a, "data": "ls\n"}),
        ("resize", {"session_id": term_sid_a, "cols": 100, "rows": 30}),
        ("close_session", {"session_id": term_sid_a}),
    ):
        with pytest.raises(ToolPermissionDeniedError):
            await term.execute(t_action, t_args, ctx_b)

    await term.execute("close_session", {"session_id": term_sid_a}, ctx_a)
    await docker.execute("destroy_sandbox", {"session_id": sid_a}, ctx_a)


@pytest.mark.asyncio
async def test_git_tool_hardening_sandbox_paths_scp_ssrf_and_eviction(
    tmp_path: Path,
) -> None:
    mgr = _MockSandboxManager()
    runner = SandboxGitRunner(mgr)
    git = GitTool(runner=runner, allowed_clone_domains=["github.com"])
    ctx = _ctx(tmp_path)

    # SCP-style SSH non-allowlisted domain escalates to SENSITIVE; malformed IPv6 does not crash
    assert (
        git.resolve_required_level("clone", {"repo_url": "git@evil.com:acme/repo.git"})
        == PermissionLevel.SENSITIVE
    )
    assert (
        git.resolve_required_level("clone", {"repo_url": "git@github.com:acme/repo.git"})
        == PermissionLevel.WORKSPACE_WRITE
    )
    assert (
        git.resolve_required_level("clone", {"repo_url": "https://[::1"})
        == PermissionLevel.WORKSPACE_WRITE
    )

    # Username-only credential never leaked in exception; SSRF & file:// netloc/%2e%2e blocked
    with pytest.raises(ToolValidationError) as raw_tok_exc:
        validate_git_remote_url(
            "https://RAW_TOKEN_VALUE_XYZ@github.com/acme/repo.git", workspace_root=tmp_path
        )
    assert "RAW_TOKEN_VALUE_XYZ" not in str(raw_tok_exc.value)
    for bad_url in (
        "file://server/share/repo",
        "file:///%2e%2e/etc/passwd",
        "http://169.254.169.254/repo.git",
        "https://127.0.0.1/repo.git",
    ):
        with pytest.raises(ToolValidationError):
            validate_git_remote_url(bad_url, workspace_root=tmp_path)

    # SandboxGitRunner uses network_enabled=True for remote clone & relative POSIX dest path
    clone_res = await git.execute(
        "clone",
        {"repo_url": "https://github.com/acme/demo.git", "destination": "clones/demo"},
        ctx,
    )
    assert clone_res.success is True
    assert mgr.configs[-1].network.enabled is True
    clone_cmd = mgr.exec_calls[-1]["command"]
    assert "clones/demo" in clone_cmd
    assert str(tmp_path) not in clone_cmd

    # Worktree create/remove emit relative POSIX paths (no host paths)
    repo_dir = tmp_path / "repo"
    wt_dir = tmp_path / ".nexus" / "worktrees" / "coder-feat"
    repo_dir.mkdir()
    wt_dir.mkdir(parents=True)
    await git.execute(
        "worktree_create",
        {
            "repo_path": "repo",
            "branch_name": "feat",
            "worktree_path": ".nexus/worktrees/coder-feat",
        },
        ctx,
    )
    assert str(tmp_path) not in mgr.exec_calls[-1]["command"]
    assert "../.nexus/worktrees/coder-feat" in mgr.exec_calls[-1]["command"]
    await git.execute(
        "worktree_remove",
        {"repo_path": "repo", "worktree_path": ".nexus/worktrees/coder-feat"},
        ctx,
    )
    assert "../.nexus/worktrees/coder-feat" in mgr.exec_calls[-1]["command"]

    # Session eviction & retry on SandboxSessionNotFoundError
    calls = 0

    async def _flaky_exec(sid: str, cmd: str, **kwargs: Any) -> _FakeCmdResult:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise SandboxSessionNotFoundError(sid)
        return _FakeCmdResult(session_id=sid, command=cmd, stdout="recovered")

    mgr.exec_command = _flaky_exec  # type: ignore[method-assign]
    rec_res = await runner.run(["status"], cwd=tmp_path, workspace_root=tmp_path)
    assert rec_res.stdout == "recovered"
    assert calls == 2

    # commit rejects null bytes; revert rejects commit_ref + paths together
    with pytest.raises(ToolValidationError):
        await git.execute("commit", {"repo_path": "repo", "message": "bad\x00msg"}, ctx)
    with pytest.raises(ToolValidationError):
        await git.execute(
            "revert",
            {"repo_path": "repo", "commit_ref": "HEAD", "paths": ["app.py"]},
            ctx,
        )


@pytest.mark.asyncio
async def test_filesystem_junctions_reserved_names_bounds_and_atomic_structure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fs = FilesystemTool()
    ctx = _ctx(tmp_path)

    # Trailing dot (.git.) and Windows reserved device names blocked
    for bad in (".git./hooks/pre-commit", "dir/foo.", "CON", "nul.txt", "sub/COM1.log"):
        with pytest.raises(ToolPathEscapeError):
            resolve_workspace_path(tmp_path, bad)

    # NTFS junction / reparse point detection via st_file_attributes
    junc_dir = tmp_path / "junction_dir"
    junc_dir.mkdir()
    orig_lstat = os.lstat
    reparse_bit = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    monkeypatch.setattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", reparse_bit, raising=False)

    def _fake_lstat(p: Any, *args: Any, **kwargs: Any) -> Any:
        res = orig_lstat(p, *args, **kwargs)
        if Path(p) == junc_dir:
            return types.SimpleNamespace(st_file_attributes=reparse_bit, st_mode=res.st_mode)
        return res

    monkeypatch.setattr(os, "lstat", _fake_lstat)
    with pytest.raises(ToolPathEscapeError):
        resolve_workspace_path(tmp_path, "junction_dir/secret.txt")
    monkeypatch.undo()

    # Atomic generate_structure: conflict raises ToolValidationError with ZERO partial writes
    (tmp_path / "existing.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(ToolValidationError):
        await fs.execute(
            "generate_structure",
            {
                "tree": {"new_dir": {"a.txt": "1"}, "existing.txt": "overwrite"},
                "overwrite": False,
            },
            ctx,
        )
    assert not (tmp_path / "new_dir").exists()
    assert (tmp_path / "existing.txt").read_text(encoding="utf-8") == "keep"

    with pytest.raises(ToolValidationError):
        await fs.execute("generate_structure", {"tree": {".": "bad"}}, ctx)

    # Bounded read_file & search_files (>2 MiB skipped)
    big_file = tmp_path / "huge.log"
    big_file.write_bytes(b"needle\n" + (b"x" * (2 * 1024 * 1024 + 64)))
    read_res = await fs.execute("read_file", {"path": "huge.log", "max_bytes": 16}, ctx)
    assert read_res.output["truncated"] is True
    assert len(read_res.output["content"]) == 16

    small_file = tmp_path / "small.log"
    small_file.write_text("needle\n", encoding="utf-8")
    search_res = await fs.execute(
        "search_files", {"pattern": "*.log", "content_query": "needle"}, ctx
    )
    assert [m["path"] for m in search_res.output["matches"]] == ["small.log"]

    # Recursive delete prunes links/junctions before descent and preserves outside targets
    if _can_create_symlink(tmp_path):
        outside_keep = tmp_path / "outside_keep_dir"
        outside_keep.mkdir()
        (outside_keep / "important.txt").write_text("preserve", encoding="utf-8")
        victim = tmp_path / "victim_dir"
        victim.mkdir()
        os.symlink(outside_keep, victim / "link_out")
        await fs.execute("delete_file", {"path": "victim_dir", "recursive": True}, ctx)
        assert not victim.exists()
        assert (outside_keep / "important.txt").read_text(encoding="utf-8") == "preserve"


@pytest.mark.asyncio
async def test_browser_ssrf_encodings_fake_approval_and_artifact_validation(
    tmp_path: Path,
) -> None:
    obfuscated_or_ssrf = [
        "http://2130706433/",
        "http://0x7f000001/",
        "http://0177.0.0.1/",
        "http://127.1/",
        "http://[::ffff:127.0.0.1]/",
        "http://100.64.0.1/",
        "http://sub.localhost/",
        "http://localhost./",
        "http://metadata.google.internal./",
        "http://[::1",
    ]
    for url in obfuscated_or_ssrf:
        with pytest.raises(ToolValidationError):
            validate_browser_url(url)

    backend = FakeBrowserBackend(allowed_domains=["allowed.example.com"])
    backend.register_download("https://other.example.com/file.txt", data=b"approved-data")
    browser = BrowserTool(
        backend=backend,
        allowed_domains=["allowed.example.com"],
        allowed_download_domains=["allowed.example.com"],
    )
    ctx = _ctx(tmp_path)

    # Empty or '.' filename rejected
    with pytest.raises(ToolValidationError):
        await browser.execute(
            "download",
            {"url": "https://allowed.example.com/a.txt", "filename": "."},
            ctx,
        )

    # Fake approval_id passed directly MUST NOT bypass domain_filter
    with pytest.raises(ToolValidationError):
        await browser.execute(
            "download",
            {"url": "https://other.example.com/file.txt", "filename": "f.txt"},
            _ctx(tmp_path, approval_id="forged-approval-id"),
        )

    # Verified approval via ToolExecutor allows non-allowlisted download once
    approvals = InMemoryApprovalStore()
    pm = PermissionManager(approval_store=approvals)
    registry = create_default_registry(
        sandbox_manager=_MockSandboxManager(),
        browser_backend=backend,
        allowed_domains=["allowed.example.com"],
        allowed_download_domains=["allowed.example.com"],
    )
    executor = ToolExecutor(registry, pm, InMemoryExecutionHistoryStore())
    profiles = build_default_agent_profiles()
    dl_args = {"url": "https://other.example.com/file.txt", "filename": "f.txt"}
    with pytest.raises(ToolApprovalRequiredError) as app_exc:
        await executor.invoke(
            tool_id="browser",
            action="download",
            arguments=dl_args,
            context=ctx,
            actor=profiles["coder"],
        )
    await approvals.approve(app_exc.value.approval_id)
    dl_res = await executor.invoke(
        tool_id="browser",
        action="download",
        arguments=dl_args,
        context=_ctx(tmp_path, approval_id=app_exc.value.approval_id),
        actor=profiles["coder"],
    )
    assert dl_res.success is True
    assert (tmp_path / "downloads" / "f.txt").read_bytes() == b"approved-data"

    # FakeBrowserBackend forwards allowed_domains on redirect & run_tests
    backend.register_page(
        "https://allowed.example.com/start",
        redirect_url="https://blocked-redir.example.com/",
    )
    with pytest.raises(ToolValidationError):
        await backend.navigate("s-dom", "https://allowed.example.com/start")
    with pytest.raises(ToolValidationError):
        await backend.run_tests(
            "s-dom", [{"op": "goto", "url": "https://blocked.example.com/"}]
        )
