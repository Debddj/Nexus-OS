"""Nexus OS — Shared Pydantic v2 data contracts across Control & Execution planes."""

from datetime import UTC, datetime
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return str(uuid4())


class NexusContract(BaseModel):
    """Base contract with strict validation defaults."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class TaskStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class PermissionOutcome(str, Enum):
    ALLOW = "allow"
    DENY = "deny"
    REQUIRE_APPROVAL = "require_approval"


class ErrorDetail(NexusContract):
    code: str
    message: str
    trace_id: str = Field(default_factory=_new_id)
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorEnvelope(NexusContract):
    error: ErrorDetail


class EventEnvelope(NexusContract):
    event_id: str = Field(default_factory=_new_id)
    event_type: str
    task_id: str | None = None
    agent_id: str | None = None
    timestamp: datetime = Field(default_factory=_utc_now)
    payload: dict[str, Any] = Field(default_factory=dict)
    source: str = "nexus-os"
    trace_id: str = Field(default_factory=_new_id)

    def to_realtime_dict(self) -> dict[str, Any]:
        """Serialize into the standard Nexus OS real-time event payload."""
        ts = self.timestamp.astimezone(UTC).isoformat().replace("+00:00", "Z")
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "task_id": self.task_id,
            "agent_id": self.agent_id,
            "timestamp": ts,
            "payload": self.payload,
        }


class RealtimeEvent(NexusContract):
    """Standard wire contract for SSE & WebSocket real-time events."""

    event_id: str = Field(default_factory=_new_id)
    event_type: str
    task_id: str | None = None
    agent_id: str | None = None
    timestamp: datetime = Field(default_factory=_utc_now)
    payload: dict[str, Any] = Field(default_factory=dict)

    def to_wire_dict(self) -> dict[str, Any]:
        ts = self.timestamp.astimezone(UTC).isoformat().replace("+00:00", "Z")
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "task_id": self.task_id,
            "agent_id": self.agent_id,
            "timestamp": ts,
            "payload": self.payload,
        }


class AgentTaskRequest(NexusContract):
    task_id: str = Field(default_factory=_new_id)
    agent_id: str = Field(pattern=r"^[a-z][a-z0-9-]{1,62}$")
    workspace_id: str
    prompt: str = Field(min_length=1)
    model_id: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)
    trace_id: str = Field(default_factory=_new_id)


class AgentTaskResult(NexusContract):
    task_id: str
    agent_id: str
    status: TaskStatus
    output: dict[str, Any] = Field(default_factory=dict)
    summary: str = ""
    artifacts: list[str] = Field(default_factory=list)
    error: ErrorDetail | None = None
    tokens_used: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0.0)


class PermissionCheckRequest(NexusContract):
    actor_id: str
    action: str
    resource: str
    workspace_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class PermissionDecision(NexusContract):
    decision: PermissionOutcome
    reason: str = ""
    policy_id: str | None = None
    checked_at: datetime = Field(default_factory=_utc_now)


class ToolInvocationRequest(NexusContract):
    invocation_id: str = Field(default_factory=_new_id)
    tool_name: str
    agent_id: str = Field(pattern=r"^[a-z][a-z0-9-]{1,62}$")
    workspace_id: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: int = Field(default=30, ge=1, le=600)


class ToolInvocationResult(NexusContract):
    invocation_id: str
    tool_name: str
    success: bool
    exit_code: int = 0
    output: dict[str, Any] = Field(default_factory=dict)
    error: ErrorDetail | None = None
    duration_ms: int = Field(default=0, ge=0)


class ModelHealthStatus(str, Enum):
    """Live health status for registered models and providers."""

    UNKNOWN = "unknown"
    ONLINE = "online"
    DEGRADED = "degraded"
    OFFLINE = "offline"
    UNCONFIGURED = "unconfigured"


class ModelCapability(str, Enum):
    """Standardized model capability identifiers."""

    CHAT = "chat"
    CODING = "coding"
    REASONING = "reasoning"
    TOOL_CALLING = "tool_calling"
    VISION = "vision"
    STRUCTURED_OUTPUT = "structured_output"
    STREAMING = "streaming"


class TaskCategory(str, Enum):
    """Task classification categories used for routing and evaluation."""

    CHAT = "chat"
    CODING = "coding"
    REASONING = "reasoning"
    TOOL_CALLING = "tool_calling"
    STRUCTURED_OUTPUT = "structured_output"
    VISION = "vision"
    ERROR_CORRECTION = "error_correction"
    CONTEXT_RETENTION = "context_retention"
    SUMMARIZATION = "summarization"
    GENERAL = "general"


class GatewayUsage(NexusContract):
    """Token and cost telemetry returned from a model gateway execution."""

    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0.0)


class ModelRoutingSummary(NexusContract):
    """Cross-plane summary of a model routing decision."""

    selected_model: str
    fallback_chain: list[str] = Field(default_factory=list)
    task_type: str
    reason: str = ""
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    budget_allowed: bool = True


__all__ = [
    "AgentTaskRequest",
    "AgentTaskResult",
    "ErrorDetail",
    "ErrorEnvelope",
    "EventEnvelope",
    "GatewayUsage",
    "ModelCapability",
    "ModelHealthStatus",
    "ModelRoutingSummary",
    "NexusContract",
    "PermissionCheckRequest",
    "PermissionDecision",
    "PermissionOutcome",
    "RealtimeEvent",
    "TaskCategory",
    "TaskStatus",
    "ToolInvocationRequest",
    "ToolInvocationResult",
]
