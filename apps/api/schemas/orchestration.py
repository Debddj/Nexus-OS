"""Nexus OS — Pydantic v2 schemas for Phase 4 Central Intelligence & Orchestration."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class IntentClassifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1)


class IntentClassifyResponse(BaseModel):
    category: str
    autonomy_level: str
    required_permission: str
    requires_approval: bool
    confidence: float
    rationale: str
    signals: list[str] = Field(default_factory=list)


class OrchestrationRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_request: str = Field(min_length=1)
    source: str = "chat"
    thread_id: str | None = None
    conversation_id: str | None = None
    project_id: str | None = None
    max_iterations: int = Field(default=3, ge=1, le=20)
    max_execution_seconds: int = Field(default=300, ge=5, le=3600)
    max_token_budget: int = Field(default=50000, ge=100)
    metadata: dict[str, Any] = Field(default_factory=dict)


class OrchestrationResumeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    response_type: str = "input"
    answer: str | None = None
    approved: bool | None = None
    decision_note: str = ""
    selected_option: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class OrchestrationRunResponse(BaseModel):
    thread_id: str
    request_id: str
    source: str
    user_request: str
    intent: str
    workflow_type: str
    active_node: str
    current_agent: str | None = None
    delegation_reason: str = ""
    assigned_agents: list[str] = Field(default_factory=list)
    approval_required: bool = False
    approval_status: str = "not_required"
    approval_id: str | None = None
    clarification_required: bool = False
    clarification_question: str | None = None
    pending_interrupt: dict[str, Any] | None = None
    execution_plan: dict[str, Any] = Field(default_factory=dict)
    completed_tasks: list[dict[str, Any]] = Field(default_factory=list)
    failed_tasks: list[dict[str, Any]] = Field(default_factory=list)
    tool_invocations: list[dict[str, Any]] = Field(default_factory=list)
    evaluation: dict[str, Any] = Field(default_factory=dict)
    node_history: list[dict[str, Any]] = Field(default_factory=list)
    loop_iteration: int = 0
    max_iterations: int = 3
    tokens_used: int = 0
    cost_usd: float = 0.0
    error: str | None = None
    status: str
    final_response: str = ""
    engine: str = "langgraph"
    started_at: datetime | None = None
    completed_at: datetime | None = None


class OrchestrationCheckpointResponse(BaseModel):
    checkpoint_id: str
    thread_id: str
    parent_checkpoint_id: str | None = None
    node_name: str
    step_number: int
    interrupt_type: str | None = None
    interrupt_payload: dict[str, Any] | None = None
    status: str
    created_at: datetime
