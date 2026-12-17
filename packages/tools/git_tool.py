"""Nexus OS — Workspace-jailed GitTool with concurrent agent worktree isolation."""

from __future__ import annotations

import asyncio
import os
import re
import shlex
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import unquote, urlparse

from pydantic import BaseModel, ConfigDict, Field

from packages.tools.browser import validate_browser_url
from packages.tools.exceptions import (
    ToolExecutionError,
    ToolTimeoutError,
    ToolValidationError,
)
from packages.tools.filesystem import resolve_workspace_path
from packages.tools.redaction import redact_secrets
from packages.tools.schemas import (
    BaseTool,
    ExecutionEnvironment,
    PermissionLevel,
    ToolActionSpec,
    ToolApprovalPolicy,
    ToolDefinition,
    ToolErrorPolicy,
    ToolExecutionContext,
    ToolResult,
)
from packages.tools.terminal import (
    SandboxManagerProtocol,
    build_sandbox_config,
    map_sandbox_exception,
)

_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")
_SCP_SSH_RE = re.compile(r"^git@[A-Za-z0-9._-]+:[A-Za-z0-9._/-]+(?:\.git)?$")


class GitCommandResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exit_code: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False


class GitRunner(Protocol):
    """Execution runner abstraction for GitTool (sandboxed or local-safe)."""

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
        network_enabled: bool = False,
    ) -> GitCommandResult: ...


class LocalSafeGitRunner:
    """Safe subprocess git runner (shell=False, hooks disabled, file protocol disabled)."""

    def __init__(self, git_binary: str = "git") -> None:
        self._git_binary = git_binary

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
        network_enabled: bool = False,
    ) -> GitCommandResult:
        _ = network_enabled
        full_argv = [
            self._git_binary,
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "protocol.file.allow=never",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "credential.helper=",
            *argv,
        ]
        proc_env = {
            **os.environ,
            **(env or {}),
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_EDITOR": "true",
            "GCM_INTERACTIVE": "never",
        }
        proc = await asyncio.create_subprocess_exec(
            *full_argv,
            cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=proc_env,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(), timeout=timeout_seconds
            )
        except TimeoutError as exc:
            proc.kill()
            await proc.wait()
            raise ToolTimeoutError(
                f"Git command timed out after {timeout_seconds}s.",
                timeout_seconds=timeout_seconds,
            ) from exc

        return GitCommandResult(
            exit_code=int(proc.returncode or 0),
            stdout=stdout_b.decode("utf-8", errors="replace"),
            stderr=stderr_b.decode("utf-8", errors="replace"),
            timed_out=False,
        )


class SandboxGitRunner:
    """Production git runner executing git inside SandboxManager Docker containers."""

    def __init__(
        self,
        sandbox_manager: SandboxManagerProtocol,
        *,
        default_image: str = "python:3.11-slim",
    ) -> None:
        self._sandbox_manager = sandbox_manager
        self._default_image = default_image
        self._sessions: dict[tuple[str, str, bool], str] = {}

    async def _get_or_create_session(
        self,
        *,
        project_id: str,
        agent_id: str | None,
        workspace_root: Path,
        timeout_seconds: int,
        network_enabled: bool = False,
    ) -> str:
        key = (project_id, agent_id or "agent", network_enabled)
        if key in self._sessions:
            return self._sessions[key]
        config = build_sandbox_config(
            project_id=project_id,
            agent_id=agent_id,
            workspace_host_path=workspace_root,
            network_enabled=network_enabled,
            timeout_seconds=timeout_seconds,
            image=self._default_image,
        )
        session = await self._sandbox_manager.create_session(config)
        sid = str(getattr(session, "session_id", ""))
        if not sid:
            raise ToolExecutionError("SandboxManager returned session without session_id.")
        self._sessions[key] = sid
        return sid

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
        network_enabled: bool = False,
    ) -> GitCommandResult:
        root_real = Path(os.path.realpath(workspace_root))
        cwd_real = Path(os.path.realpath(cwd))
        try:
            rel = cwd_real.relative_to(root_real).as_posix()
        except ValueError:
            rel = "."
        container_workdir = "/workspace" if rel in ("", ".") else f"/workspace/{rel}"

        full_argv = [
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "protocol.file.allow=never",
            *argv,
        ]
        cmd_str = shlex.join(full_argv)
        merged_env = {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_EDITOR": "true",
            **(env or {}),
        }
        key = (project_id, agent_id or "agent", network_enabled)
        try:
            sid = await self._get_or_create_session(
                project_id=project_id,
                agent_id=agent_id,
                workspace_root=root_real,
                timeout_seconds=timeout_seconds,
                network_enabled=network_enabled,
            )
            try:
                res = await self._sandbox_manager.exec_command(
                    sid,
                    cmd_str,
                    timeout_seconds=timeout_seconds,
                    env=merged_env,
                    workdir=container_workdir,
                )
            except Exception as exc:
                if type(exc).__name__ == "SandboxSessionNotFoundError":
                    self._sessions.pop(key, None)
                    sid = await self._get_or_create_session(
                        project_id=project_id,
                        agent_id=agent_id,
                        workspace_root=root_real,
                        timeout_seconds=timeout_seconds,
                        network_enabled=network_enabled,
                    )
                    res = await self._sandbox_manager.exec_command(
                        sid,
                        cmd_str,
                        timeout_seconds=timeout_seconds,
                        env=merged_env,
                        workdir=container_workdir,
                    )
                else:
                    raise
        except Exception as exc:
            raise map_sandbox_exception(exc, tool_id="git") from exc

        return GitCommandResult(
            exit_code=int(getattr(res, "exit_code", 0)),
            stdout=str(getattr(res, "stdout", "")),
            stderr=str(getattr(res, "stderr", "")),
            timed_out=bool(getattr(res, "timed_out", False)),
        )


def _reject_null_bytes(value: str | None, field_name: str) -> None:
    if value is not None and "\x00" in value:
        raise ToolValidationError(f"Argument '{field_name}' contains null byte.")


def _reject_leading_dash(value: str | None, field_name: str) -> None:
    if value is None:
        return
    if value.startswith("-"):
        raise ToolValidationError(
            f"Argument '{field_name}' must not start with '-' (flag injection rejected)."
        )
    _reject_null_bytes(value, field_name)


def _sanitize_slug(value: str) -> str:
    cleaned = _SAFE_SLUG_RE.sub("-", value.strip()).strip("-.")
    return cleaned or "default"


def validate_git_remote_url(
    repo_url: str,
    *,
    workspace_root: Path,
    allowed_domains: list[str] | None = None,
) -> tuple[str, bool]:
    """Validate git clone URL and return (safe_url, is_allowlisted_domain)."""
    _reject_leading_dash(repo_url, "repo_url")
    trimmed = repo_url.strip()
    if not trimmed:
        raise ToolValidationError("repo_url must not be empty.")
    if trimmed.lower().startswith("ext::"):
        raise ToolValidationError("Git 'ext::' remote transport is forbidden.")

    if _SCP_SSH_RE.match(trimmed):
        host_part = trimmed.split("@", 1)[1].split(":", 1)[0].strip().lower().rstrip(".")
        validate_browser_url(
            f"https://{host_part}/",
            allowed_domains=None,
            allow_localhost=False,
        )
        allowlisted = _is_domain_allowlisted(host_part, allowed_domains)
        return trimmed, allowlisted

    try:
        parsed = urlparse(trimmed)
        raw_hostname = parsed.hostname
    except ValueError as exc:
        raise ToolValidationError(f"Malformed git remote URL: {exc}") from exc

    scheme = parsed.scheme.lower()
    if scheme == "file":
        if parsed.netloc:
            raise ToolValidationError("file:// URLs with a non-empty host/netloc are forbidden.")
        raw_file_path = unquote(parsed.path)
        if "\x00" in raw_file_path:
            raise ToolValidationError("file:// URL path contains null byte.")
        if os.name == "nt" and raw_file_path.startswith("/") and len(raw_file_path) > 2:
            if raw_file_path[2] == ":":
                raw_file_path = raw_file_path[1:]
        resolve_workspace_path(workspace_root, raw_file_path, allow_nonexistent=False)
        return trimmed, True

    if scheme not in ("https", "http", "ssh"):
        raise ToolValidationError(f"Unsupported git remote URL scheme '{scheme or 'none'}'.")

    if parsed.username or parsed.password:
        safe_host = raw_hostname or "<unknown>"
        safe_display = f"{scheme}://[REDACTED]@{safe_host}{parsed.path}"
        raise ToolValidationError(
            f"Embedded credentials in git URL '{safe_display}' are forbidden."
        )

    if not raw_hostname:
        raise ToolValidationError("Git remote URL must specify a hostname.")

    if scheme in ("http", "https"):
        validate_browser_url(trimmed, allowed_domains=None, allow_localhost=False)
    else:
        validate_browser_url(
            f"https://{raw_hostname}/",
            allowed_domains=None,
            allow_localhost=False,
        )

    allowlisted = _is_domain_allowlisted(raw_hostname.lower().rstrip("."), allowed_domains)
    return trimmed, allowlisted


def _is_domain_allowlisted(host: str, allowed_domains: list[str] | None) -> bool:
    if not allowed_domains:
        return True
    host_l = host.lower()
    for domain in allowed_domains:
        d = domain.lower().lstrip(".")
        if host_l == d or host_l.endswith(f".{d}"):
            return True
    return False


# ---------------------------------------------------------------------------
# Pydantic Input / Output Schemas
# ---------------------------------------------------------------------------


class GitStatusInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo_path: str = "."
    worktree_path: str | None = None


class GitCloneInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo_url: str
    destination: str | None = None
    branch: str | None = None
    depth: int | None = Field(default=None, ge=1, le=10000)
    isolated_for_agent: str | None = None


class GitCreateBranchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo_path: str = "."
    worktree_path: str | None = None
    branch_name: str
    base_ref: str | None = None
    checkout: bool = True


class GitCommitInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo_path: str = "."
    worktree_path: str | None = None
    message: str = Field(min_length=1)
    paths: list[str] | None = None
    stage_all: bool = True
    author_name: str | None = None
    author_email: str | None = None


class GitDiffInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo_path: str = "."
    worktree_path: str | None = None
    base_ref: str | None = None
    target_ref: str | None = None
    staged: bool = False
    paths: list[str] | None = None


class GitWorktreeCreateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo_path: str = "."
    branch_name: str
    agent_id: str | None = None
    base_ref: str = "HEAD"
    worktree_path: str | None = None


class GitWorktreeListInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo_path: str = "."


class GitWorktreeRemoveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo_path: str = "."
    worktree_path: str
    force: bool = False


class GitSwitchBranchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo_path: str = "."
    worktree_path: str | None = None
    branch_name: str
    force: bool = False


class GitRevertInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo_path: str = "."
    worktree_path: str | None = None
    commit_ref: str | None = None
    paths: list[str] | None = None


class GitGeneratePatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo_path: str = "."
    worktree_path: str | None = None
    base_ref: str | None = None
    target_ref: str | None = None
    paths: list[str] | None = None
    patch_path: str | None = None


class GitEnvelopeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal[
        "status",
        "clone",
        "create_branch",
        "commit",
        "diff",
        "worktree_create",
        "worktree_list",
        "worktree_remove",
        "switch_branch",
        "revert",
        "generate_patch",
    ]
    repo_path: str = "."
    worktree_path: str | None = None
    repo_url: str | None = None
    destination: str | None = None
    branch: str | None = None
    branch_name: str | None = None
    base_ref: str | None = None
    target_ref: str | None = None
    commit_ref: str | None = None
    message: str | None = None
    paths: list[str] | None = None
    stage_all: bool = True
    staged: bool = False
    author_name: str | None = None
    author_email: str | None = None
    agent_id: str | None = None
    isolated_for_agent: str | None = None
    patch_path: str | None = None
    depth: int | None = None
    checkout: bool = True
    force: bool = False


class GitOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str
    stdout: str = ""
    stderr: str = ""
    exit_code: int = 0
    worktree_path: str | None = None
    patch: str | None = None
    patch_path: str | None = None
    worktrees: list[dict[str, Any]] | None = None


class GitTool(BaseTool):
    """Workspace-jailed Git operations with concurrent agent worktree isolation."""

    def __init__(
        self,
        runner: GitRunner | None = None,
        *,
        allowed_clone_domains: list[str] | None = None,
    ) -> None:
        self._runner: GitRunner = runner or LocalSafeGitRunner()
        self._allowed_clone_domains = allowed_clone_domains

        self.definition = ToolDefinition(
            identifier="git",
            description=(
                "Safe workspace-jailed Git operations supporting isolated agent worktrees, "
                "branching, committing, diffing, reverting, and patch generation."
            ),
            input_schema=GitEnvelopeInput.model_json_schema(),
            output_schema=GitOutput.model_json_schema(),
            permission_requirements=PermissionLevel.WORKSPACE_WRITE,
            action_permissions={
                "status": PermissionLevel.READ,
                "diff": PermissionLevel.READ,
                "worktree_list": PermissionLevel.READ,
                "clone": PermissionLevel.WORKSPACE_WRITE,
                "create_branch": PermissionLevel.WORKSPACE_WRITE,
                "commit": PermissionLevel.WORKSPACE_WRITE,
                "worktree_create": PermissionLevel.WORKSPACE_WRITE,
                "worktree_remove": PermissionLevel.WORKSPACE_WRITE,
                "switch_branch": PermissionLevel.WORKSPACE_WRITE,
                "revert": PermissionLevel.WORKSPACE_WRITE,
                "generate_patch": PermissionLevel.WORKSPACE_WRITE,
            },
            execution_environment=ExecutionEnvironment.WORKSPACE_JAILED,
            timeout_seconds=60,
            error_handling=ToolErrorPolicy(
                retryable=False,
                max_retries=0,
                fail_closed=True,
                error_codes=[
                    "PATH_ESCAPE_DENIED",
                    "TOOL_VALIDATION_ERROR",
                    "TOOL_EXECUTION_ERROR",
                    "TOOL_TIMEOUT",
                ],
            ),
            approval_requirements=ToolApprovalPolicy(
                requires_approval=False,
                approval_actions=[],
                reason_template=(
                    "Sensitive git operation '{action}' on '{resource}' requires approval."
                ),
            ),
            actions={
                act: ToolActionSpec(
                    action=act,
                    permission_level=lvl,
                )
                for act, lvl in {
                    "status": PermissionLevel.READ,
                    "diff": PermissionLevel.READ,
                    "worktree_list": PermissionLevel.READ,
                    "clone": PermissionLevel.WORKSPACE_WRITE,
                    "create_branch": PermissionLevel.WORKSPACE_WRITE,
                    "commit": PermissionLevel.WORKSPACE_WRITE,
                    "worktree_create": PermissionLevel.WORKSPACE_WRITE,
                    "worktree_remove": PermissionLevel.WORKSPACE_WRITE,
                    "switch_branch": PermissionLevel.WORKSPACE_WRITE,
                    "revert": PermissionLevel.WORKSPACE_WRITE,
                    "generate_patch": PermissionLevel.WORKSPACE_WRITE,
                }.items()
            },
        )

    def resolve_required_level(
        self,
        action: str,
        arguments: dict[str, Any],
    ) -> PermissionLevel:
        if action == "clone" and self._allowed_clone_domains:
            repo_url = str(arguments.get("repo_url") or "").strip()
            host = ""
            if _SCP_SSH_RE.match(repo_url):
                host = repo_url.split("@", 1)[1].split(":", 1)[0].strip().lower().rstrip(".")
            elif repo_url:
                try:
                    parsed = urlparse(repo_url)
                    host = (parsed.hostname or "").strip().lower().rstrip(".")
                except ValueError:
                    host = ""
            if host and not _is_domain_allowlisted(host, self._allowed_clone_domains):
                return PermissionLevel.SENSITIVE
        if action in ("switch_branch", "worktree_remove") and bool(arguments.get("force")):
            return PermissionLevel.SENSITIVE
        return super().resolve_required_level(action, arguments)

    def resolve_resource(self, action: str, arguments: dict[str, Any]) -> str:
        if action == "clone" and arguments.get("repo_url"):
            return str(redact_secrets(str(arguments["repo_url"])))
        target = arguments.get("worktree_path") or arguments.get("repo_path") or "."
        return f"git:{action}:{target}"

    def _resolve_repo_cwd(
        self, workspace_root: Path, repo_path: str, worktree_path: str | None = None
    ) -> Path:
        raw = worktree_path or repo_path
        resolved = resolve_workspace_path(
            workspace_root, raw, allow_nonexistent=False, allow_symlinks=False
        )
        if not resolved.is_dir():
            raise ToolValidationError(f"Repository path '{raw}' is not a directory.")
        return resolved

    def _validate_rel_paths(
        self, workspace_root: Path, cwd: Path, paths: list[str] | None
    ) -> list[str]:
        if not paths:
            return []
        validated: list[str] = []
        for p in paths:
            _reject_leading_dash(p, "paths")
            resolved = resolve_workspace_path(
                workspace_root,
                str(cwd / p) if not Path(p).is_absolute() else p,
                allow_nonexistent=True,
                allow_symlinks=False,
            )
            try:
                rel = resolved.relative_to(cwd).as_posix()
            except ValueError as exc:
                raise ToolValidationError(
                    f"Path '{p}' is outside target git working tree."
                ) from exc
            validated.append(rel or ".")
        return validated

    async def execute(
        self,
        action: str,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult:
        root = Path(os.path.realpath(context.workspace_root))
        timeout = context.timeout_seconds or self.definition.timeout_seconds

        if action == "status":
            params = GitStatusInput.model_validate(arguments)
            cwd = self._resolve_repo_cwd(root, params.repo_path, params.worktree_path)
            res = await self._runner.run(
                ["status", "--short", "--branch"],
                cwd=cwd,
                workspace_root=root,
                project_id=context.project_id,
                agent_id=context.agent_id,
                timeout_seconds=timeout,
            )
            return self._to_tool_result(context, action, res)

        if action == "clone":
            params = GitCloneInput.model_validate(arguments)
            safe_url, _ = validate_git_remote_url(
                params.repo_url,
                workspace_root=root,
                allowed_domains=self._allowed_clone_domains,
            )
            _reject_leading_dash(params.branch, "branch")

            if params.isolated_for_agent:
                agent_slug = _sanitize_slug(params.isolated_for_agent)
                dest_name = _sanitize_slug(
                    params.destination
                    or Path(urlparse(safe_url).path).stem
                    or "repo"
                )
                raw_dest = f".nexus/clones/{agent_slug}/{dest_name}"
            else:
                raw_dest = params.destination or "repo"

            dest_path = resolve_workspace_path(
                root,
                raw_dest,
                allow_nonexistent=True,
                allow_symlinks=False,
                reject_git_hooks=True,
            )
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            rel_dest = os.path.relpath(dest_path, root).replace("\\", "/")
            needs_network = bool(
                _SCP_SSH_RE.match(safe_url) or urlparse(safe_url).scheme.lower() != "file"
            )
            argv = ["clone"]
            if params.branch:
                argv.extend(["--branch", params.branch])
            if params.depth is not None:
                argv.extend(["--depth", str(params.depth)])
            argv.extend(["--", safe_url, rel_dest])
            res = await self._runner.run(
                argv,
                cwd=root,
                workspace_root=root,
                project_id=context.project_id,
                agent_id=context.agent_id,
                timeout_seconds=timeout,
                network_enabled=needs_network,
            )
            return self._to_tool_result(
                context,
                action,
                res,
                extra={"destination": dest_path.relative_to(root).as_posix()},
            )

        if action == "create_branch":
            params = GitCreateBranchInput.model_validate(arguments)
            _reject_leading_dash(params.branch_name, "branch_name")
            _reject_leading_dash(params.base_ref, "base_ref")
            cwd = self._resolve_repo_cwd(root, params.repo_path, params.worktree_path)
            argv = ["branch", "--", params.branch_name]
            if params.base_ref:
                argv.append(params.base_ref)
            res = await self._runner.run(
                argv,
                cwd=cwd,
                workspace_root=root,
                project_id=context.project_id,
                agent_id=context.agent_id,
                timeout_seconds=timeout,
            )
            if res.exit_code == 0 and params.checkout:
                res = await self._runner.run(
                    ["switch", "--", params.branch_name],
                    cwd=cwd,
                    workspace_root=root,
                    project_id=context.project_id,
                    agent_id=context.agent_id,
                    timeout_seconds=timeout,
                )
            return self._to_tool_result(context, action, res)

        if action == "switch_branch":
            params = GitSwitchBranchInput.model_validate(arguments)
            _reject_leading_dash(params.branch_name, "branch_name")
            cwd = self._resolve_repo_cwd(root, params.repo_path, params.worktree_path)
            argv = ["switch"]
            if params.force:
                argv.append("--force")
            argv.extend(["--", params.branch_name])
            res = await self._runner.run(
                argv,
                cwd=cwd,
                workspace_root=root,
                project_id=context.project_id,
                agent_id=context.agent_id,
                timeout_seconds=timeout,
            )
            return self._to_tool_result(context, action, res)

        if action == "commit":
            params = GitCommitInput.model_validate(arguments)
            _reject_null_bytes(params.message, "message")
            _reject_null_bytes(params.author_name, "author_name")
            _reject_null_bytes(params.author_email, "author_email")
            cwd = self._resolve_repo_cwd(root, params.repo_path, params.worktree_path)
            rel_paths = self._validate_rel_paths(root, cwd, params.paths)
            if rel_paths:
                stage_res = await self._runner.run(
                    ["add", "--", *rel_paths],
                    cwd=cwd,
                    workspace_root=root,
                    project_id=context.project_id,
                    agent_id=context.agent_id,
                    timeout_seconds=timeout,
                )
                if stage_res.exit_code != 0:
                    return self._to_tool_result(context, action, stage_res)
            elif params.stage_all:
                stage_res = await self._runner.run(
                    ["add", "-A"],
                    cwd=cwd,
                    workspace_root=root,
                    project_id=context.project_id,
                    agent_id=context.agent_id,
                    timeout_seconds=timeout,
                )
                if stage_res.exit_code != 0:
                    return self._to_tool_result(context, action, stage_res)

            author_name = params.author_name or "Nexus Agent"
            author_email = params.author_email or "agent@nexus.local"
            argv = [
                "-c",
                f"user.name={author_name}",
                "-c",
                f"user.email={author_email}",
                "commit",
                "-m",
                params.message,
            ]
            if rel_paths:
                argv.extend(["--", *rel_paths])
            res = await self._runner.run(
                argv,
                cwd=cwd,
                workspace_root=root,
                project_id=context.project_id,
                agent_id=context.agent_id,
                timeout_seconds=timeout,
            )
            return self._to_tool_result(context, action, res)

        if action == "diff":
            params = GitDiffInput.model_validate(arguments)
            _reject_leading_dash(params.base_ref, "base_ref")
            _reject_leading_dash(params.target_ref, "target_ref")
            cwd = self._resolve_repo_cwd(root, params.repo_path, params.worktree_path)
            rel_paths = self._validate_rel_paths(root, cwd, params.paths)
            argv = ["diff"]
            if params.staged:
                argv.append("--cached")
            if params.base_ref or params.target_ref:
                argv.append("--end-of-options")
            if params.base_ref:
                argv.append(params.base_ref)
            if params.target_ref:
                argv.append(params.target_ref)
            argv.extend(["--", *rel_paths])
            res = await self._runner.run(
                argv,
                cwd=cwd,
                workspace_root=root,
                project_id=context.project_id,
                agent_id=context.agent_id,
                timeout_seconds=timeout,
            )
            return self._to_tool_result(context, action, res)

        if action == "worktree_create":
            params = GitWorktreeCreateInput.model_validate(arguments)
            _reject_leading_dash(params.branch_name, "branch_name")
            _reject_leading_dash(params.base_ref, "base_ref")
            cwd = self._resolve_repo_cwd(root, params.repo_path)
            agent_slug = _sanitize_slug(params.agent_id or context.agent_id)
            branch_slug = _sanitize_slug(params.branch_name)
            raw_wt = (
                params.worktree_path or f".nexus/worktrees/{agent_slug}-{branch_slug}"
            )
            wt_path = resolve_workspace_path(
                root,
                raw_wt,
                allow_nonexistent=True,
                allow_symlinks=False,
                reject_git_hooks=True,
            )
            wt_path.parent.mkdir(parents=True, exist_ok=True)
            rel_wt = os.path.relpath(wt_path, cwd).replace("\\", "/")
            argv = [
                "worktree",
                "add",
                "-b",
                params.branch_name,
                "--",
                rel_wt,
                params.base_ref,
            ]
            res = await self._runner.run(
                argv,
                cwd=cwd,
                workspace_root=root,
                project_id=context.project_id,
                agent_id=context.agent_id,
                timeout_seconds=timeout,
            )
            return self._to_tool_result(
                context,
                action,
                res,
                extra={"worktree_path": wt_path.relative_to(root).as_posix()},
            )

        if action == "worktree_list":
            params = GitWorktreeListInput.model_validate(arguments)
            cwd = self._resolve_repo_cwd(root, params.repo_path)
            res = await self._runner.run(
                ["worktree", "list", "--porcelain"],
                cwd=cwd,
                workspace_root=root,
                project_id=context.project_id,
                agent_id=context.agent_id,
                timeout_seconds=timeout,
            )
            worktrees = _parse_worktree_porcelain(res.stdout) if res.exit_code == 0 else []
            return self._to_tool_result(
                context, action, res, extra={"worktrees": worktrees}
            )

        if action == "worktree_remove":
            params = GitWorktreeRemoveInput.model_validate(arguments)
            cwd = self._resolve_repo_cwd(root, params.repo_path)
            wt_path = resolve_workspace_path(
                root, params.worktree_path, allow_nonexistent=False, allow_symlinks=False
            )
            rel_wt = os.path.relpath(wt_path, cwd).replace("\\", "/")
            argv = ["worktree", "remove"]
            if params.force:
                argv.append("--force")
            argv.extend(["--", rel_wt])
            res = await self._runner.run(
                argv,
                cwd=cwd,
                workspace_root=root,
                project_id=context.project_id,
                agent_id=context.agent_id,
                timeout_seconds=timeout,
            )
            return self._to_tool_result(context, action, res)

        if action == "revert":
            params = GitRevertInput.model_validate(arguments)
            if not params.commit_ref and not params.paths:
                raise ToolValidationError("git revert requires 'commit_ref' or 'paths'.")
            if params.commit_ref and params.paths:
                raise ToolValidationError(
                    "git revert accepts either 'commit_ref' or 'paths', not both together."
                )
            _reject_leading_dash(params.commit_ref, "commit_ref")
            cwd = self._resolve_repo_cwd(root, params.repo_path, params.worktree_path)
            rel_paths = self._validate_rel_paths(root, cwd, params.paths)

            if params.commit_ref:
                res = await self._runner.run(
                    ["revert", "--no-edit", "--", params.commit_ref],
                    cwd=cwd,
                    workspace_root=root,
                    project_id=context.project_id,
                    agent_id=context.agent_id,
                    timeout_seconds=timeout,
                )
            else:
                res = await self._runner.run(
                    ["checkout", "HEAD", "--", *rel_paths],
                    cwd=cwd,
                    workspace_root=root,
                    project_id=context.project_id,
                    agent_id=context.agent_id,
                    timeout_seconds=timeout,
                )
            return self._to_tool_result(context, action, res)

        if action == "generate_patch":
            params = GitGeneratePatchInput.model_validate(arguments)
            _reject_leading_dash(params.base_ref, "base_ref")
            _reject_leading_dash(params.target_ref, "target_ref")
            cwd = self._resolve_repo_cwd(root, params.repo_path, params.worktree_path)
            rel_paths = self._validate_rel_paths(root, cwd, params.paths)

            argv = ["diff"]
            if params.base_ref or params.target_ref:
                argv.append("--end-of-options")
            if params.base_ref:
                argv.append(params.base_ref)
            if params.target_ref:
                argv.append(params.target_ref)
            argv.extend(["--", *rel_paths])
            res = await self._runner.run(
                argv,
                cwd=cwd,
                workspace_root=root,
                project_id=context.project_id,
                agent_id=context.agent_id,
                timeout_seconds=timeout,
            )
            extra: dict[str, Any] = {"patch": res.stdout}
            if res.exit_code == 0 and params.patch_path:
                patch_file = resolve_workspace_path(
                    root,
                    params.patch_path,
                    allow_nonexistent=True,
                    allow_symlinks=False,
                    reject_git_hooks=True,
                )
                patch_file.parent.mkdir(parents=True, exist_ok=True)
                patch_file.write_bytes(res.stdout.encode("utf-8"))
                extra["patch_path"] = patch_file.relative_to(root).as_posix()
            return self._to_tool_result(context, action, res, extra=extra)

        raise ToolValidationError(f"Unsupported git action '{action}'.")

    def _to_tool_result(
        self,
        context: ToolExecutionContext,
        action: str,
        res: GitCommandResult,
        *,
        extra: dict[str, Any] | None = None,
    ) -> ToolResult:
        output = {
            "action": action,
            "exit_code": res.exit_code,
            "stdout": redact_secrets(res.stdout),
            "stderr": redact_secrets(res.stderr),
            **(extra or {}),
        }
        return ToolResult(
            invocation_id=context.invocation_id,
            tool_id=self.definition.identifier,
            action=action,
            success=(res.exit_code == 0 and not res.timed_out),
            exit_code=res.exit_code,
            timed_out=res.timed_out,
            error=redact_secrets(res.stderr) if res.exit_code != 0 else None,
            output=output,
        )


def _parse_worktree_porcelain(stdout: str) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] = {}
    for line in stdout.splitlines():
        if not line.strip():
            if current:
                entries.append(current)
                current = {}
            continue
        if " " in line:
            key, val = line.split(" ", 1)
            current[key] = val
        else:
            current[line] = True
    if current:
        entries.append(current)
    return entries
