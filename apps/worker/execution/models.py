"""Nexus OS — Phase 6 Durable Workflow & Error Recovery models (Steps 6.1–6.6)."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


def utc_now() -> datetime:
    return datetime.now(UTC)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:12]}"


class WorkflowCategory(str, Enum):
    """Canonical workflow categories (Step 6.1)."""

    SHORT_RUNNING = "short_running"
    LONG_RUNNING = "long_running"
    SCHEDULED = "scheduled"


class WorkflowStatus(str, Enum):
    """Durable workflow lifecycle states (Steps 6.3 & 6.4)."""

    PENDING = "pending"
    RUNNING = "running"
    PAUSED_MANUAL = "paused_manual"
    PAUSED_ERROR = "paused_error"
    PAUSED_APPROVAL = "paused_approval"
    PAUSED_SHUTDOWN = "paused_shutdown"
    SCHEDULED = "scheduled"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ErrorType(str, Enum):
    """All 9 classified failure categories (Step 6.5)."""

    NETWORK_TIMEOUT = "network_timeout"
    RATE_LIMIT = "rate_limit"
    MODEL_UNAVAILABLE = "model_unavailable"
    INVALID_MODEL_OUTPUT = "invalid_model_output"
    TOOL_FAILURE = "tool_failure"
    SANDBOX_FAILURE = "sandbox_failure"
    REPEATED_TEST_FAILURE = "repeated_test_failure"
    MISSING_USER_INFO = "missing_user_info"
    PERMISSION_DENIED = "permission_denied"


class RecoveryAction(str, Enum):
    """Recovery actions paired with each ErrorType (Step 6.5)."""

    RETRY_WITH_BACKOFF = "retry_with_backoff"
    WAIT_AND_RETRY = "wait_and_retry"
    SWITCH_PROVIDER = "switch_provider"
    RETRY_WITH_CORRECTION = "retry_with_correction"
    RE_EVALUATE_INVOCATION = "re_evaluate_invocation"
    RECREATE_SANDBOX = "recreate_sandbox"
    ASSIGN_DEBUGGER = "assign_debugger"
    ASK_USER = "ask_user"
    REQUEST_APPROVAL = "request_approval"


class TriggerType(str, Enum):
    """Supported scheduler trigger types (Step 6.6)."""

    ONE_TIME = "one_time"
    REPEATING = "repeating"
    TIME_BASED = "time_based"
    EVENT_BASED = "event_based"
    DEPENDENCY_BASED = "dependency_based"


# Responsibility matrix ensuring zero duplicate retry/lifecycle ownership (Step 6.2)
RESPONSIBILITY_MATRIX: dict[str, str] = {
    "durable_lifecycle": "temporal_engine",
    "stage_persistence_and_checkpoints": "temporal_engine",
    "outer_retry_backoff_and_recovery": "temporal_engine",
    "pause_resume_and_shutdown_recovery": "temporal_engine",
    "scheduling_and_triggers": "temporal_engine",
    "stage_internal_reasoning": "langgraph",
    "tool_and_agent_prompt_synthesis": "langgraph",
    "local_decision_evaluation": "langgraph",
}


class WorkflowNodeSpec(BaseModel):
    """Single node inside a visual/durable workflow definition (Step 6.7)."""

    model_config = ConfigDict(extra="forbid")

    node_id: str
    node_type: str = "agent"  # trigger | agent | tool | condition | approval
    label: str
    agent_id: str | None = None
    tool_id: str | None = None
    condition: str | None = None
    approval_required: bool = False
    max_retries: int = Field(default=2, ge=0, le=10)
    retry_backoff_seconds: float = Field(default=1.0, ge=0.0, le=120.0)
    position: dict[str, float] = Field(default_factory=lambda: {"x": 0.0, "y": 0.0})
    config: dict[str, Any] = Field(default_factory=dict)


class WorkflowEdgeSpec(BaseModel):
    """Directed edge between two nodes inside a visual workflow definition (Step 6.7)."""

    model_config = ConfigDict(extra="forbid")

    edge_id: str = Field(default_factory=lambda: new_id("edge"))
    source: str
    target: str
    label: str | None = None
    condition: str | None = None


class WorkflowDefinition(BaseModel):
    """Saved visual & executable workflow graph definition (Step 6.7)."""

    model_config = ConfigDict(extra="forbid")

    workflow_id: str = Field(default_factory=lambda: new_id("wf"))
    name: str
    description: str = ""
    category: WorkflowCategory = WorkflowCategory.LONG_RUNNING
    nodes: list[WorkflowNodeSpec] = Field(default_factory=list)
    edges: list[WorkflowEdgeSpec] = Field(default_factory=list)
    trigger_type: TriggerType = TriggerType.ONE_TIME
    trigger_config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class DurableFailureRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stage: str
    error_type: str
    message: str
    recovery_action: str
    attempt: int = 1
    timestamp: datetime = Field(default_factory=utc_now)


class DurableWorkflowRecord(BaseModel):
    """Persisted record of a durable workflow execution (Step 6.3)."""

    model_config = ConfigDict(extra="forbid")

    execution_id: str = Field(default_factory=lambda: new_id("dwf"))
    workflow_type: str
    category: WorkflowCategory = WorkflowCategory.LONG_RUNNING
    owner_id: str | None = None
    current_stage: str = "init"
    status: WorkflowStatus = WorkflowStatus.PENDING
    progress_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    started_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    checkpoint: dict[str, Any] = Field(default_factory=dict)
    pending_actions: list[str] = Field(default_factory=list)
    completed_actions: list[str] = Field(default_factory=list)
    failures: list[DurableFailureRecord] = Field(default_factory=list)
    stage_attempts: dict[str, int] = Field(default_factory=dict)
    pause_reason: str | None = None
    approval_id: str | None = None
    backend: str = "durable_db"  # durable_db | temporal
    metadata: dict[str, Any] = Field(default_factory=dict)
