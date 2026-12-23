"""Nexus OS — Unified Execution Request contract (Improvement 1)."""

from __future__ import annotations

from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from packages.execution_runtime.execution_context import ExecutionContext


class ExecutionTarget(str, Enum):
    AGENT = "agent"
    TOOL = "tool"
    MODEL = "model"
    WORKFLOW = "workflow"
    SANDBOX = "sandbox"
    MEDIA = "media"


class ExecutionRequest(BaseModel):
    """Single consistent execution request usable across agents, tools, models, sandboxes, and media."""

    model_config = ConfigDict(extra="forbid")

    request_id: str = Field(default_factory=lambda: f"exec_{uuid4().hex[:12]}")
    target: ExecutionTarget
    operation: str
    payload: dict[str, Any] = Field(default_factory=dict)
    context: ExecutionContext = Field(default_factory=ExecutionContext)
    required_permission: str = "read"  # read | workspace_write | sensitive
    preferred_provider: str | None = None
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    timeout_seconds: float = Field(default=60.0, gt=0.0)
    queue_timeout_seconds: float | None = Field(default=None, gt=0.0)
    approval_granted: bool = False
    expected_result: str = ""
