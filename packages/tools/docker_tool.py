"""Nexus OS — Sandboxed DockerTool backed strictly by SandboxManager."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from packages.tools.exceptions import (
    ToolExecutionError,
    ToolPermissionDeniedError,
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
from packages.tools.terminal import (
    SandboxManagerProtocol,
    build_sandbox_config,
    extract_session_project_id,
    map_sandbox_exception,
    maybe_await,
    verify_session_ownership,
)


class CreateSandboxInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str | None = None
    image: str = "python:3.11-slim"
    cpus: float = Field(default=1.0, gt=0.0, le=16.0)
    memory_mb: int = Field(default=512, ge=64, le=32768)
    pids_limit: int = Field(default=128, ge=16, le=4096)
    network_enabled: bool = False
    default_timeout_seconds: int = Field(default=30, ge=1, le=600)
    idle_ttl_seconds: int = Field(default=1800, ge=30, le=86400)
    env: dict[str, str] = Field(default_factory=dict)


class ExecInSandboxInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str
    command: str = Field(min_length=1)
    timeout_seconds: int | None = Field(default=None, ge=1, le=600)
    workdir: str | None = None
    env: dict[str, str] | None = None


class InspectSandboxInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str


class DestroySandboxInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str


class ListSandboxesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str | None = None


class DockerEnvelopeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal[
        "create_sandbox",
        "exec_in_sandbox",
        "inspect_sandbox",
        "destroy_sandbox",
        "list_sandboxes",
    ]
    project_id: str | None = None
    session_id: str | None = None
    command: str | None = None
    image: str = "python:3.11-slim"
    cpus: float = 1.0
    memory_mb: int = 512
    pids_limit: int = 128
    network_enabled: bool = False
    default_timeout_seconds: int = 30
    idle_ttl_seconds: int = 1800
    timeout_seconds: int | None = None
    workdir: str | None = None
    env: dict[str, str] | None = None


class DockerOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str
    session_id: str | None = None
    session: dict[str, Any] | None = None
    sessions: list[dict[str, Any]] | None = None
    exit_code: int = 0
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False


def _serialize_session(session: Any) -> dict[str, Any]:
    if isinstance(session, BaseModel):
        return session.model_dump(mode="json")
    if isinstance(session, dict):
        return dict(session)
    return {
        "session_id": getattr(session, "session_id", None),
        "container_id": getattr(session, "container_id", None),
        "container_name": getattr(session, "container_name", None),
        "project_id": getattr(session, "project_id", None),
        "agent_id": getattr(session, "agent_id", None),
        "state": getattr(session, "state", None),
        "rootless": getattr(session, "rootless", False),
    }


class DockerTool(BaseTool):
    """Managed container sandbox lifecycle tool backed by SandboxManager."""

    def __init__(self, sandbox_manager: SandboxManagerProtocol | None = None) -> None:
        self._sandbox_manager = sandbox_manager
        self._tracked_sessions: dict[str, Any] = {}

        self.definition = ToolDefinition(
            identifier="docker",
            description=(
                "Create, inspect, execute inside, list, and destroy isolated Docker sandboxes "
                "via SandboxManager."
            ),
            input_schema=DockerEnvelopeInput.model_json_schema(),
            output_schema=DockerOutput.model_json_schema(),
            permission_requirements=PermissionLevel.WORKSPACE_WRITE,
            action_permissions={
                "inspect_sandbox": PermissionLevel.READ,
                "list_sandboxes": PermissionLevel.READ,
                "create_sandbox": PermissionLevel.WORKSPACE_WRITE,
                "exec_in_sandbox": PermissionLevel.WORKSPACE_WRITE,
                "destroy_sandbox": PermissionLevel.WORKSPACE_WRITE,
            },
            execution_environment=ExecutionEnvironment.SANDBOX_CONTAINER,
            timeout_seconds=120,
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
                    "Docker sandbox action '{action}' with network or elevated limits "
                    "requires approval."
                ),
            ),
            actions={
                "inspect_sandbox": ToolActionSpec(
                    action="inspect_sandbox",
                    description="Inspect metadata and state of a sandbox session.",
                    permission_level=PermissionLevel.READ,
                    input_schema=InspectSandboxInput.model_json_schema(),
                ),
                "list_sandboxes": ToolActionSpec(
                    action="list_sandboxes",
                    description="List active managed sandbox sessions.",
                    permission_level=PermissionLevel.READ,
                    input_schema=ListSandboxesInput.model_json_schema(),
                ),
                "create_sandbox": ToolActionSpec(
                    action="create_sandbox",
                    description="Create a hardened Docker sandbox container session.",
                    permission_level=PermissionLevel.WORKSPACE_WRITE,
                    input_schema=CreateSandboxInput.model_json_schema(),
                ),
                "exec_in_sandbox": ToolActionSpec(
                    action="exec_in_sandbox",
                    description="Execute a command inside an existing sandbox session.",
                    permission_level=PermissionLevel.WORKSPACE_WRITE,
                    input_schema=ExecInSandboxInput.model_json_schema(),
                ),
                "destroy_sandbox": ToolActionSpec(
                    action="destroy_sandbox",
                    description="Forcefully stop and remove a sandbox container session.",
                    permission_level=PermissionLevel.WORKSPACE_WRITE,
                    input_schema=DestroySandboxInput.model_json_schema(),
                ),
            },
        )

    def resolve_required_level(
        self,
        action: str,
        arguments: dict[str, Any],
    ) -> PermissionLevel:
        if action == "create_sandbox":
            if bool(arguments.get("network_enabled")):
                return PermissionLevel.SENSITIVE
            try:
                cpus_raw = arguments.get("cpus", 1.0)
                mem_raw = arguments.get("memory_mb", 512)
                cpus = float(1.0 if cpus_raw is None else cpus_raw)
                memory_mb = int(512 if mem_raw is None else mem_raw)
            except (ValueError, TypeError):
                return super().resolve_required_level(action, arguments)
            if cpus > 4.0 or memory_mb > 4096:
                return PermissionLevel.SENSITIVE
        return super().resolve_required_level(action, arguments)

    def resolve_resource(self, action: str, arguments: dict[str, Any]) -> str:
        if arguments.get("session_id"):
            return f"docker:{action}:{arguments['session_id']}"
        if arguments.get("project_id"):
            return f"docker:{action}:{arguments['project_id']}"
        return f"docker:{action}"

    def _require_manager(self) -> SandboxManagerProtocol:
        if self._sandbox_manager is None:
            raise ToolExecutionError(
                "DockerTool requires a configured SandboxManager.",
                code="SANDBOX_UNAVAILABLE",
            )
        return self._sandbox_manager

    async def execute(
        self,
        action: str,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult:
        manager = self._require_manager()
        try:
            if action == "create_sandbox":
                params = CreateSandboxInput.model_validate(arguments)
                if params.project_id is not None and params.project_id != context.project_id:
                    raise ToolPermissionDeniedError(
                        f"Project '{params.project_id}' does not match context project.",
                        tool_id=self.definition.identifier,
                        action=action,
                        agent_id=context.agent_id,
                    )
                project_id = context.project_id
                config = build_sandbox_config(
                    project_id=project_id,
                    agent_id=context.agent_id,
                    workspace_host_path=context.workspace_root,
                    network_enabled=params.network_enabled,
                    timeout_seconds=params.default_timeout_seconds,
                    image=params.image,
                    cpus=params.cpus,
                    memory_mb=params.memory_mb,
                    pids_limit=params.pids_limit,
                    idle_ttl_seconds=params.idle_ttl_seconds,
                    env=params.env,
                )
                session = await manager.create_session(config)
                serialized = _serialize_session(session)
                sid = str(serialized.get("session_id") or "")
                if sid:
                    self._tracked_sessions[sid] = serialized
                return ToolResult(
                    invocation_id=context.invocation_id,
                    tool_id=self.definition.identifier,
                    action=action,
                    success=True,
                    exit_code=0,
                    output={"action": action, "session_id": sid, "session": serialized},
                )

            if action == "exec_in_sandbox":
                params = ExecInSandboxInput.model_validate(arguments)
                await verify_session_ownership(
                    manager,
                    params.session_id,
                    context.project_id,
                    tool_id=self.definition.identifier,
                    agent_id=context.agent_id,
                    tracked_sessions=self._tracked_sessions,
                    require_found=True,
                )
                timeout = params.timeout_seconds or context.timeout_seconds or 60
                cmd_result = await manager.exec_command(
                    params.session_id,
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
                        "action": action,
                        "session_id": params.session_id,
                        "exit_code": exit_code,
                        "stdout": redact_secrets(getattr(cmd_result, "stdout", "")),
                        "stderr": redact_secrets(getattr(cmd_result, "stderr", "")),
                        "timed_out": timed_out,
                    },
                )

            if action == "inspect_sandbox":
                params = InspectSandboxInput.model_validate(arguments)
                session_obj: Any = None
                if hasattr(manager, "inspect_session"):
                    session_obj = await maybe_await(manager.inspect_session(params.session_id))
                elif hasattr(manager, "get_session"):
                    session_obj = await maybe_await(manager.get_session(params.session_id))
                elif hasattr(manager, "sessions") and isinstance(manager.sessions, dict):
                    session_obj = manager.sessions.get(params.session_id)
                else:
                    session_obj = self._tracked_sessions.get(params.session_id)

                if session_obj is None:
                    raise ToolExecutionError(
                        f"Sandbox session '{params.session_id}' not found.",
                        code="SANDBOX_SESSION_NOT_FOUND",
                    )
                owner_project_id = extract_session_project_id(session_obj)
                if owner_project_id is not None and owner_project_id != context.project_id:
                    raise ToolPermissionDeniedError(
                        (
                            f"Sandbox session '{params.session_id}' belongs to another project "
                            f"and cannot be accessed by project '{context.project_id}'."
                        ),
                        tool_id=self.definition.identifier,
                        action=action,
                        agent_id=context.agent_id,
                    )
                return ToolResult(
                    invocation_id=context.invocation_id,
                    tool_id=self.definition.identifier,
                    action=action,
                    success=True,
                    exit_code=0,
                    output={
                        "action": action,
                        "session_id": params.session_id,
                        "session": _serialize_session(session_obj),
                    },
                )

            if action == "destroy_sandbox":
                params = DestroySandboxInput.model_validate(arguments)
                await verify_session_ownership(
                    manager,
                    params.session_id,
                    context.project_id,
                    tool_id=self.definition.identifier,
                    agent_id=context.agent_id,
                    tracked_sessions=self._tracked_sessions,
                    require_found=True,
                )
                await manager.destroy_session(params.session_id)
                self._tracked_sessions.pop(params.session_id, None)
                return ToolResult(
                    invocation_id=context.invocation_id,
                    tool_id=self.definition.identifier,
                    action=action,
                    success=True,
                    exit_code=0,
                    output={"action": action, "session_id": params.session_id},
                )

            if action == "list_sandboxes":
                params = ListSandboxesInput.model_validate(arguments)
                if params.project_id is not None and params.project_id != context.project_id:
                    raise ToolPermissionDeniedError(
                        f"Project '{params.project_id}' does not match context project.",
                        tool_id=self.definition.identifier,
                        action=action,
                        agent_id=context.agent_id,
                    )
                raw_sessions: list[Any] = []
                if hasattr(manager, "list_sessions"):
                    raw_sessions = list(await maybe_await(manager.list_sessions()))
                elif hasattr(manager, "sessions") and isinstance(manager.sessions, dict):
                    raw_sessions = list(manager.sessions.values())
                else:
                    raw_sessions = list(self._tracked_sessions.values())

                serialized_list = [
                    item
                    for item in (_serialize_session(raw) for raw in raw_sessions)
                    if item.get("project_id") == context.project_id
                ]
                return ToolResult(
                    invocation_id=context.invocation_id,
                    tool_id=self.definition.identifier,
                    action=action,
                    success=True,
                    exit_code=0,
                    output={"action": action, "sessions": serialized_list},
                )

            raise ToolValidationError(f"Unsupported docker action '{action}'.")
        except (ToolValidationError, ToolExecutionError, ToolPermissionDeniedError):
            raise
        except ValidationError as exc:
            raise ToolValidationError(redact_secrets(str(exc))) from exc
        except Exception as exc:
            raise map_sandbox_exception(exc, tool_id=self.definition.identifier) from exc
