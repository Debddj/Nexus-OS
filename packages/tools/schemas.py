"""Nexus OS — Core Pydantic v2 schemas for tools, permissions, and execution results."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class PermissionLevel(str, Enum):
    """Ordered permission tiers enforced in code before tool execution."""

    READ = "read"
    WORKSPACE_WRITE = "workspace_write"
    SENSITIVE = "sensitive"

    @property
    def rank(self) -> int:
        return _PERMISSION_RANK[self]

    def __lt__(self, other: object) -> bool:
        if isinstance(other, PermissionLevel):
            return self.rank < other.rank
        return NotImplemented

    def __le__(self, other: object) -> bool:
        if isinstance(other, PermissionLevel):
            return self.rank <= other.rank
        return NotImplemented

    def __gt__(self, other: object) -> bool:
        if isinstance(other, PermissionLevel):
            return self.rank > other.rank
        return NotImplemented

    def __ge__(self, other: object) -> bool:
        if isinstance(other, PermissionLevel):
            return self.rank >= other.rank
        return NotImplemented


_PERMISSION_RANK: dict[PermissionLevel, int] = {
    PermissionLevel.READ: 1,
    PermissionLevel.WORKSPACE_WRITE: 2,
    PermissionLevel.SENSITIVE: 3,
}


class ExecutionEnvironment(str, Enum):
    """Execution boundary where a tool runs."""

    WORKSPACE_JAILED = "workspace_jailed"
    SANDBOX_CONTAINER = "sandbox_container"
    BROWSER_SANDBOX = "browser_sandbox"
    EXTERNAL_ADAPTER = "external_adapter"
    CONTROL_PLANE = "control_plane"


class ToolActionSpec(BaseModel):
    """Metadata and schema for an individual action on a tool."""

    model_config = ConfigDict(extra="forbid")

    action: str
    description: str = ""
    permission_level: PermissionLevel = PermissionLevel.READ
    requires_approval: bool = False
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_schema: dict[str, Any] = Field(default_factory=dict)


class ToolErrorPolicy(BaseModel):
    """Error handling contract for a registered tool."""

    model_config = ConfigDict(extra="forbid")

    retryable: bool = False
    max_retries: int = Field(default=0, ge=0, le=10)
    fail_closed: bool = True
    error_codes: list[str] = Field(default_factory=list)


class ToolApprovalPolicy(BaseModel):
    """Approval gate policy metadata for a registered tool."""

    model_config = ConfigDict(extra="forbid")

    requires_approval: bool = False
    approval_actions: list[str] = Field(default_factory=list)
    reason_template: str = "Action '{action}' on tool '{tool_id}' requires human approval."


class ToolDefinition(BaseModel):
    """Canonical definition of a registered Nexus OS tool with all 9 required attributes."""

    model_config = ConfigDict(extra="forbid")

    identifier: str
    description: str
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_schema: dict[str, Any] = Field(default_factory=dict)
    permission_requirements: PermissionLevel = PermissionLevel.READ
    action_permissions: dict[str, PermissionLevel] = Field(default_factory=dict)
    execution_environment: ExecutionEnvironment
    timeout_seconds: int = Field(default=30, ge=1, le=600)
    error_handling: ToolErrorPolicy = Field(default_factory=ToolErrorPolicy)
    approval_requirements: ToolApprovalPolicy = Field(default_factory=ToolApprovalPolicy)
    actions: dict[str, ToolActionSpec] = Field(default_factory=dict)


class ToolResult(BaseModel):
    """Standardized output returned by every tool invocation."""

    model_config = ConfigDict(extra="forbid")

    invocation_id: str | None = None
    tool_id: str
    action: str
    success: bool
    exit_code: int = 0
    output: dict[str, Any] = Field(default_factory=dict)
    output_reference: str | None = None
    error: str | None = None
    error_code: str | None = None
    timed_out: bool = False
    duration_ms: int = Field(default=0, ge=0)


class ToolExecutionContext(BaseModel):
    """Runtime execution context passed into tool handlers."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    invocation_id: str = Field(default_factory=lambda: str(uuid4()))
    agent_id: str
    project_id: str = "default"
    workspace_root: Path
    task_id: str | None = None
    execution_id: str | None = None
    timeout_seconds: int | None = Field(default=None, ge=1, le=600)
    approval_id: str | None = None
    approval_verified: bool = False


@dataclass
class ToolSpec:
    """Backward-compatible lightweight tool descriptor preserved from Phase 0."""

    name: str
    description: str
    handler: Callable[..., Any] | None = None


class ToolHandler(Protocol):
    """Structural interface implemented by all Nexus OS tool handlers."""

    @property
    def definition(self) -> ToolDefinition: ...

    async def execute(
        self,
        action: str,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult: ...


class BaseTool(ABC):
    """Abstract base class for Nexus OS tools providing dynamic permission & resource hooks."""

    definition: ToolDefinition

    def resolve_required_level(
        self,
        action: str,
        arguments: dict[str, Any],
    ) -> PermissionLevel:
        return self.definition.action_permissions.get(
            action, self.definition.permission_requirements
        )

    def resolve_resource(self, action: str, arguments: dict[str, Any]) -> str:
        return f"{self.definition.identifier}:{action}"

    def requires_approval(self, action: str, arguments: dict[str, Any]) -> bool:
        return False

    @abstractmethod
    async def execute(
        self,
        action: str,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult:
        raise NotImplementedError

