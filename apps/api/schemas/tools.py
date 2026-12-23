"""Pydantic v2 schemas for Tool Registry, Invocation, and Execution History API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ToolInvokeRequest(BaseModel):
    """Request payload for invoking a registered tool action."""

    model_config = ConfigDict(extra="forbid")

    agent_id: str | None = None
    action: str = Field(min_length=1, max_length=128)
    arguments: dict[str, Any] = Field(default_factory=dict)
    project_id: str | None = None
    task_id: str | None = None
    approval_id: str | None = None
    timeout_seconds: int | None = Field(default=None, ge=1, le=600)


class ToolInvokeResponse(BaseModel):
    """Response returned on synchronous tool execution completion (HTTP 200)."""

    invocation_id: str
    tool_id: str
    action: str
    status: str = "completed"
    success: bool
    exit_code: int = 0
    output: dict[str, Any] = Field(default_factory=dict)
    output_reference: str | None = None
    error: str | None = None
    duration_ms: int = 0


class ToolApprovalPendingResponse(BaseModel):
    """Response returned when a tool invocation requires human approval (HTTP 202)."""

    invocation_id: str
    status: str = "waiting_approval"
    approval_id: str
    tool_id: str
    action: str
    resource: str
    reason: str


class ToolExecutionResponse(BaseModel):
    """Serialized ToolExecution history entry."""

    model_config = ConfigDict(from_attributes=True)

    invocation_id: str
    calling_agent: str
    tool_id: str
    action: str
    sanitized_input: dict[str, Any] = Field(default_factory=dict)
    started_at: datetime | None = None
    ended_at: datetime | None = None
    duration_ms: int | None = None
    output_reference: str | None = None
    output_summary: dict[str, Any] | None = None
    exit_code: int | None = None
    error: str | None = None
    permission_level: str
    permission_decision: str
    approval_id: str | None = None
    status: str
    project_id: str | None = None
    task_id: str | None = None
    execution_id: str | None = None


class ToolDefinitionResponse(BaseModel):
    """Serialized ToolDefinition metadata returned by GET /api/v1/tools."""

    identifier: str
    description: str
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_schema: dict[str, Any] = Field(default_factory=dict)
    permission_requirements: str
    action_permissions: dict[str, str] = Field(default_factory=dict)
    execution_environment: str
    timeout_seconds: int
    error_handling: dict[str, Any] = Field(default_factory=dict)
    approval_requirements: dict[str, Any] = Field(default_factory=dict)
    actions: dict[str, Any] = Field(default_factory=dict)
