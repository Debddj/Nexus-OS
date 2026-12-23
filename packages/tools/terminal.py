"""Nexus OS — Sandboxed TerminalTool delegating strictly to SandboxManager."""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from packages.tools.exceptions import (
    ToolExecutionError,
    ToolPermissionDeniedError,
    ToolTimeoutError,
    ToolValidationError,
)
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


class SandboxManagerProtocol(Protocol):
    """Contract matching packages.sandbox.manager.SandboxManager."""

    async def create_session(self, config: Any) -> Any: ...

    async def exec_command(
        self,
        session_id: str,
        command: str,
        *,
        timeout_seconds: int | None = None,
        env: dict[str, str] | None = None,
        workdir: str | None = None,
    ) -> Any: ...

    async def open_interactive_shell(
        self,
        session_id: str,
        *,
        cols: int = 80,
        rows: int = 24,
        command: list[str] | None = None,
    ) -> Any: ...

    async def destroy_session(self, session_id: str) -> None: ...


class _FallbackResourceLimits(BaseModel):
    cpus: float = 1.0
    memory_mb: int = 512
    memory_swap_mb: int = 512
    pids_limit: int = 128
    nofile_limit: int = 1024
    tmpfs_size_mb: int = 256


class _FallbackNetworkPolicy(BaseModel):
    enabled: bool = False
    mode: Literal["none", "bridge", "restricted"] = "none"
    allowed_domains: list[str] = Field(default_factory=list)
    dns_servers: list[str] = Field(default_factory=list)


class _FallbackSandboxConfig(BaseModel):
    project_id: str
    agent_id: str | None = None
    workspace_host_path: Path
    container_workdir: str = "/workspace"
    image: str = "python:3.11-slim"
    shell: str = "/bin/sh"
    resources: _FallbackResourceLimits = Field(default_factory=_FallbackResourceLimits)
    network: _FallbackNetworkPolicy = Field(default_factory=_FallbackNetworkPolicy)
    default_timeout_seconds: int = 30
    idle_ttl_seconds: int = 1800
    read_only_rootfs: bool = True
    uid: int = 1000
    gid: int = 1000
    env: dict[str, str] = Field(default_factory=lambda: {"HOME": "/tmp"})


def build_sandbox_config(
    *,
    project_id: str,
    agent_id: str | None,
    workspace_host_path: Path,
    network_enabled: bool = False,
    timeout_seconds: int = 30,
    image: str = "python:3.11-slim",
    cpus: float = 1.0,
    memory_mb: int = 512,
    pids_limit: int = 128,
    idle_ttl_seconds: int = 1800,
    env: dict[str, str] | None = None,
) -> Any:
    """Build SandboxConfig using packages.sandbox.models or a compatible fallback."""
    net_mode: Literal["none", "bridge"] = "bridge" if network_enabled else "none"
    merged_env = {"HOME": "/tmp", **(env or {})}

    try:
        from packages.sandbox.models import NetworkPolicy, ResourceLimits, SandboxConfig

        return SandboxConfig(
            project_id=project_id,
            agent_id=agent_id,
            workspace_host_path=workspace_host_path,
            image=image,
            resources=ResourceLimits(
                cpus=cpus,
                memory_mb=memory_mb,
                memory_swap_mb=memory_mb,
                pids_limit=pids_limit,
            ),
            network=NetworkPolicy(enabled=network_enabled, mode=net_mode),
            default_timeout_seconds=timeout_seconds,
            idle_ttl_seconds=idle_ttl_seconds,
            env=merged_env,
        )
    except ImportError:
        return _FallbackSandboxConfig(
            project_id=project_id,
            agent_id=agent_id,
            workspace_host_path=workspace_host_path,
            image=image,
            resources=_FallbackResourceLimits(
                cpus=cpus,
                memory_mb=memory_mb,
                memory_swap_mb=memory_mb,
                pids_limit=pids_limit,
            ),
            network=_FallbackNetworkPolicy(enabled=network_enabled, mode=net_mode),
            default_timeout_seconds=timeout_seconds,
            idle_ttl_seconds=idle_ttl_seconds,
            env=merged_env,
        )


def map_sandbox_exception(
    exc: Exception, *, tool_id: str = "terminal"
) -> ToolExecutionError | ToolPermissionDeniedError:
    """Translate packages.sandbox exceptions into typed ToolError instances."""
    name = type(exc).__name__
    msg = str(redact_secrets(str(exc)))
    if name == "SandboxTimeoutError":
        return ToolTimeoutError(msg)
    if name == "SandboxSecurityError":
        return ToolPermissionDeniedError(msg, tool_id=tool_id)
    if name == "SandboxUnavailableError":
        return ToolExecutionError(msg, code="SANDBOX_UNAVAILABLE")
    if name == "SandboxSessionNotFoundError":
        return ToolExecutionError(msg, code="SANDBOX_SESSION_NOT_FOUND")
    return ToolExecutionError(msg, code="SANDBOX_ERROR")


async def maybe_await(value: Any) -> Any:
    """Await value if awaitable, otherwise return it synchronously."""
    if inspect.isawaitable(value):
        return await value
    return value


def extract_session_project_id(session_obj: Any) -> str | None:
    """Extract project_id from a sandbox session model, dataclass, or dict."""
    if session_obj is None:
        return None
    if isinstance(session_obj, dict):
        val = session_obj.get("project_id")
        return str(val) if val is not None else None
    val = getattr(session_obj, "project_id", None)
    return str(val) if val is not None else None


async def verify_session_ownership(
    manager: SandboxManagerProtocol,
    session_id: str,
    expected_project_id: str,
    *,
    tool_id: str,
    agent_id: str,
    session_projects: dict[str, str] | None = None,
    tracked_sessions: dict[str, Any] | None = None,
    require_found: bool = False,
) -> Any:
    """Resolve session if inspectable and enforce project_id ownership."""
    session_obj: Any = None
    manager_can_lookup = False
    if hasattr(manager, "get_session"):
        manager_can_lookup = True
        session_obj = await maybe_await(manager.get_session(session_id))
    elif hasattr(manager, "inspect_session"):
        manager_can_lookup = True
        session_obj = await maybe_await(manager.inspect_session(session_id))
    elif hasattr(manager, "sessions") and isinstance(manager.sessions, dict):
        manager_can_lookup = True
        session_obj = manager.sessions.get(session_id)

    if session_obj is None and tracked_sessions is not None:
        session_obj = tracked_sessions.get(session_id)

    if session_obj is None and manager_can_lookup and require_found:
        raise ToolExecutionError(
            f"Sandbox session '{session_id}' not found.",
            code="SANDBOX_SESSION_NOT_FOUND",
        )

    owner_project_id = extract_session_project_id(session_obj)
    if owner_project_id is None and session_projects is not None:
        owner_project_id = session_projects.get(session_id)

    if owner_project_id is not None and owner_project_id != expected_project_id:
        raise ToolPermissionDeniedError(
            (
                f"Sandbox session '{session_id}' belongs to another project "
                f"and cannot be accessed by project '{expected_project_id}'."
            ),
            tool_id=tool_id,
            agent_id=agent_id,
        )

    if session_obj is None and require_found:
        raise ToolExecutionError(
            f"Sandbox session '{session_id}' not found.",
            code="SANDBOX_SESSION_NOT_FOUND",
        )
    return session_obj


class TerminalExecInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str | None = None
    command: str = Field(min_length=1)
    session_id: str | None = None
    timeout_seconds: int | None = Field(default=None, ge=1, le=600)
    network_enabled: bool = False
    workdir: str | None = None
    env: dict[str, str] | None = None


class TerminalOpenSessionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str | None = None
    cols: int = Field(default=80, ge=10, le=500)
    rows: int = Field(default=24, ge=4, le=200)
    command: list[str] | None = None
    network_enabled: bool = False
    timeout_seconds: int | None = Field(default=None, ge=1, le=600)


class TerminalSendInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str
    data: str


class TerminalResizeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str
    cols: int = Field(ge=10, le=500)
    rows: int = Field(ge=4, le=200)


class TerminalCloseSessionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str


class TerminalEnvelopeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["exec", "open_session", "send_input", "resize", "close_session"]
    project_id: str | None = None
    command: str | list[str] | None = None
    session_id: str | None = None
    timeout_seconds: int | None = None
    network_enabled: bool = False
    workdir: str | None = None
    env: dict[str, str] | None = None
    data: str | None = None
    cols: int = 80
    rows: int = 24


class TerminalOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str
    session_id: str | None = None
    command: str | None = None
    exit_code: int = 0
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    duration_ms: int = 0
    truncated: bool = False


class TerminalTool(BaseTool):
    """Sandboxed command and interactive shell tool backed strictly by SandboxManager."""

    def __init__(
        self,
        sandbox_manager: SandboxManagerProtocol | None = None,
        *,
        default_image: str = "python:3.11-slim",
    ) -> None:
        self._sandbox_manager = sandbox_manager
        self._default_image = default_image
        self._interactive_shells: dict[str, Any] = {}
        self._project_sessions: dict[tuple[str, str, bool], str] = {}
        self._session_projects: dict[str, str] = {}

        self.definition = ToolDefinition(
            identifier="terminal",
            description=(
                "Execute commands and manage interactive terminal sessions strictly inside an "
                "isolated Docker sandbox container."
            ),
            input_schema=TerminalEnvelopeInput.model_json_schema(),
            output_schema=TerminalOutput.model_json_schema(),
            permission_requirements=PermissionLevel.WORKSPACE_WRITE,
            action_permissions={
                "exec": PermissionLevel.WORKSPACE_WRITE,
                "open_session": PermissionLevel.WORKSPACE_WRITE,
                "send_input": PermissionLevel.WORKSPACE_WRITE,
                "resize": PermissionLevel.WORKSPACE_WRITE,
                "close_session": PermissionLevel.WORKSPACE_WRITE,
            },
            execution_environment=ExecutionEnvironment.SANDBOX_CONTAINER,
            timeout_seconds=60,
            error_handling=ToolErrorPolicy(
                retryable=False,
                max_retries=0,
                fail_closed=True,
                error_codes=[
                    "SANDBOX_UNAVAILABLE",
                    "SANDBOX_SESSION_NOT_FOUND",
                    "TOOL_TIMEOUT",
                    "TOOL_EXECUTION_ERROR",
                ],
            ),
            approval_requirements=ToolApprovalPolicy(
                requires_approval=False,
                approval_actions=[],
                reason_template=(
                    "Terminal action '{action}' with elevated network/policy requires approval."
                ),
            ),
            actions={
                "exec": ToolActionSpec(
                    action="exec",
                    description="Run a command inside the sandbox container.",
                    permission_level=PermissionLevel.WORKSPACE_WRITE,
                    input_schema=TerminalExecInput.model_json_schema(),
                ),
                "open_session": ToolActionSpec(
                    action="open_session",
                    description="Open an interactive shell inside a sandbox container.",
                    permission_level=PermissionLevel.WORKSPACE_WRITE,
                    input_schema=TerminalOpenSessionInput.model_json_schema(),
                ),
                "send_input": ToolActionSpec(
                    action="send_input",
                    description="Send stdin input to an open interactive shell session.",
                    permission_level=PermissionLevel.WORKSPACE_WRITE,
                    input_schema=TerminalSendInput.model_json_schema(),
                ),
                "resize": ToolActionSpec(
                    action="resize",
                    description="Resize an interactive shell PTY.",
                    permission_level=PermissionLevel.WORKSPACE_WRITE,
                    input_schema=TerminalResizeInput.model_json_schema(),
                ),
                "close_session": ToolActionSpec(
                    action="close_session",
                    description="Terminate and destroy a sandbox terminal session.",
                    permission_level=PermissionLevel.WORKSPACE_WRITE,
                    input_schema=TerminalCloseSessionInput.model_json_schema(),
                ),
            },
        )

    def resolve_required_level(
        self,
        action: str,
        arguments: dict[str, Any],
    ) -> PermissionLevel:
        if action in ("exec", "open_session") and bool(arguments.get("network_enabled")):
            return PermissionLevel.SENSITIVE
        return super().resolve_required_level(action, arguments)

    def resolve_resource(self, action: str, arguments: dict[str, Any]) -> str:
        if action == "exec" and arguments.get("command"):
            return f"terminal:exec:{str(arguments['command'])[:80]}"
        if arguments.get("session_id"):
            return f"terminal:{action}:{arguments['session_id']}"
        return f"terminal:{action}"

    def _require_manager(self) -> SandboxManagerProtocol:
        if self._sandbox_manager is None:
            raise ToolExecutionError(
                "TerminalTool requires a configured SandboxManager "
                "(host execution is forbidden).",
                code="SANDBOX_UNAVAILABLE",
            )
        return self._sandbox_manager

    async def _ensure_session(
        self,
        *,
        project_id: str,
        agent_id: str,
        workspace_root: Path,
        network_enabled: bool,
        timeout_seconds: int,
        session_id: str | None = None,
    ) -> str:
        manager = self._require_manager()
        if session_id:
            await verify_session_ownership(
                manager,
                session_id,
                project_id,
                tool_id=self.definition.identifier,
                agent_id=agent_id,
                session_projects=self._session_projects,
                require_found=True,
            )
            return session_id
        cache_key = (project_id, agent_id, network_enabled)
        existing = self._project_sessions.get(cache_key)
        if existing:
            is_alive = True
            if hasattr(manager, "get_session"):
                try:
                    await maybe_await(manager.get_session(existing))
                except Exception:
                    is_alive = False
            elif hasattr(manager, "sessions") and isinstance(manager.sessions, dict):
                is_alive = existing in manager.sessions
            if is_alive:
                return existing
            self._project_sessions.pop(cache_key, None)
            self._session_projects.pop(existing, None)
        config = build_sandbox_config(
            project_id=project_id,
            agent_id=agent_id,
            workspace_host_path=workspace_root,
            network_enabled=network_enabled,
            timeout_seconds=timeout_seconds,
            image=self._default_image,
        )
        session = await manager.create_session(config)
        sid = str(getattr(session, "session_id", ""))
        if not sid:
            raise ToolExecutionError("SandboxManager returned session without session_id.")
        self._project_sessions[cache_key] = sid
        self._session_projects[sid] = project_id
        return sid

    async def execute(
        self,
        action: str,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult:
        manager = self._require_manager()
        try:
            if action == "exec":
                params = TerminalExecInput.model_validate(arguments)
                if params.project_id is not None and params.project_id != context.project_id:
                    raise ToolPermissionDeniedError(
                        f"Project '{params.project_id}' does not match context project.",
                        tool_id=self.definition.identifier,
                        action=action,
                        agent_id=context.agent_id,
                    )
                project_id = context.project_id
                timeout = params.timeout_seconds or context.timeout_seconds or 30
                sid = await self._ensure_session(
                    project_id=project_id,
                    agent_id=context.agent_id,
                    workspace_root=context.workspace_root,
                    network_enabled=params.network_enabled,
                    timeout_seconds=timeout,
                    session_id=params.session_id,
                )
                cmd_result = await manager.exec_command(
                    sid,
                    params.command,
                    timeout_seconds=timeout,
                    env=params.env,
                    workdir=params.workdir,
                )
                timed_out = bool(getattr(cmd_result, "timed_out", False))
                exit_code = int(getattr(cmd_result, "exit_code", 0))
                return ToolResult(
                    invocation_id=context.invocation_id,
                    tool_id=self.definition.identifier,
                    action=action,
                    success=(exit_code == 0 and not timed_out),
                    exit_code=exit_code,
                    timed_out=timed_out,
                    duration_ms=int(getattr(cmd_result, "duration_ms", 0)),
                    output={
                        "action": "exec",
                        "session_id": sid,
                        "command": redact_secrets(params.command),
                        "exit_code": exit_code,
                        "stdout": redact_secrets(getattr(cmd_result, "stdout", "")),
                        "stderr": redact_secrets(getattr(cmd_result, "stderr", "")),
                        "timed_out": timed_out,
                        "truncated": bool(getattr(cmd_result, "truncated", False)),
                    },
                )

            if action == "open_session":
                params = TerminalOpenSessionInput.model_validate(arguments)
                if params.project_id is not None and params.project_id != context.project_id:
                    raise ToolPermissionDeniedError(
                        f"Project '{params.project_id}' does not match context project.",
                        tool_id=self.definition.identifier,
                        action=action,
                        agent_id=context.agent_id,
                    )
                project_id = context.project_id
                timeout = params.timeout_seconds or context.timeout_seconds or 30
                sid = await self._ensure_session(
                    project_id=project_id,
                    agent_id=context.agent_id,
                    workspace_root=context.workspace_root,
                    network_enabled=params.network_enabled,
                    timeout_seconds=timeout,
                )
                shell = await manager.open_interactive_shell(
                    sid,
                    cols=params.cols,
                    rows=params.rows,
                    command=params.command,
                )
                self._interactive_shells[sid] = shell
                self._session_projects[sid] = project_id
                return ToolResult(
                    invocation_id=context.invocation_id,
                    tool_id=self.definition.identifier,
                    action=action,
                    success=True,
                    exit_code=0,
                    output={"action": "open_session", "session_id": sid},
                )

            if action == "send_input":
                params = TerminalSendInput.model_validate(arguments)
                await verify_session_ownership(
                    manager,
                    params.session_id,
                    context.project_id,
                    tool_id=self.definition.identifier,
                    agent_id=context.agent_id,
                    session_projects=self._session_projects,
                    require_found=False,
                )
                shell = self._interactive_shells.get(params.session_id)
                if shell is None:
                    raise ToolExecutionError(
                        f"Interactive shell session '{params.session_id}' is not open.",
                        code="SANDBOX_SESSION_NOT_FOUND",
                    )
                await shell.write_stdin(params.data)
                return ToolResult(
                    invocation_id=context.invocation_id,
                    tool_id=self.definition.identifier,
                    action=action,
                    success=True,
                    exit_code=0,
                    output={"action": "send_input", "session_id": params.session_id},
                )

            if action == "resize":
                params = TerminalResizeInput.model_validate(arguments)
                await verify_session_ownership(
                    manager,
                    params.session_id,
                    context.project_id,
                    tool_id=self.definition.identifier,
                    agent_id=context.agent_id,
                    session_projects=self._session_projects,
                    require_found=False,
                )
                shell = self._interactive_shells.get(params.session_id)
                if shell is None:
                    raise ToolExecutionError(
                        f"Interactive shell session '{params.session_id}' is not open.",
                        code="SANDBOX_SESSION_NOT_FOUND",
                    )
                await shell.resize(params.cols, params.rows)
                return ToolResult(
                    invocation_id=context.invocation_id,
                    tool_id=self.definition.identifier,
                    action=action,
                    success=True,
                    exit_code=0,
                    output={
                        "action": "resize",
                        "session_id": params.session_id,
                        "cols": params.cols,
                        "rows": params.rows,
                    },
                )

            if action == "close_session":
                params = TerminalCloseSessionInput.model_validate(arguments)
                await verify_session_ownership(
                    manager,
                    params.session_id,
                    context.project_id,
                    tool_id=self.definition.identifier,
                    agent_id=context.agent_id,
                    session_projects=self._session_projects,
                    require_found=True,
                )
                shell = self._interactive_shells.pop(params.session_id, None)
                if shell is not None and hasattr(shell, "terminate"):
                    await shell.terminate(force=True)
                await manager.destroy_session(params.session_id)
                self._session_projects.pop(params.session_id, None)
                for key, cached_sid in list(self._project_sessions.items()):
                    if cached_sid == params.session_id:
                        self._project_sessions.pop(key, None)
                return ToolResult(
                    invocation_id=context.invocation_id,
                    tool_id=self.definition.identifier,
                    action=action,
                    success=True,
                    exit_code=0,
                    output={"action": "close_session", "session_id": params.session_id},
                )

            raise ToolValidationError(f"Unsupported terminal action '{action}'.")
        except (ToolValidationError, ToolExecutionError, ToolPermissionDeniedError):
            raise
        except ValidationError as exc:
            raise ToolValidationError(redact_secrets(str(exc))) from exc
        except Exception as exc:
            raise map_sandbox_exception(exc, tool_id=self.definition.identifier) from exc
