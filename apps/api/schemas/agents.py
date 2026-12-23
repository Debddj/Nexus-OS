"""Pydantic v2 schemas for agents, executions, and approvals."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AgentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    slug: str
    name: str
    role: str = ""
    description: str = ""
    status: str = "idle"
    default_model_id: str = "claude-sonnet-4"
    execution_count: int = 0
    is_enabled: bool = True
    created_at: datetime | None = None
    updated_at: datetime | None = None


class AgentExecuteRequest(BaseModel):
    task_id: str | None = None
    prompt: str | None = None
    input_payload: dict[str, Any] = Field(default_factory=dict)


class ExecutionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    agent_id: str
    task_id: str | None = None
    status: str
    tokens_used: int = 0
    cost_usd: float = 0.0
    summary: str | None = None
    created_at: datetime | None = None
    completed_at: datetime | None = None


class ApprovalDecisionRequest(BaseModel):
    decision: str = Field(pattern="^(approved|rejected)$")
    reason: str | None = None


class ApprovalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    task_id: str | None = None
    execution_id: str | None = None
    action: str
    resource: str
    status: str
    reason: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
