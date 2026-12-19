"""Nexus OS — Phase 5 Software Factory & Agent Registry API schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AgentRegistryEntryResponse(BaseModel):
    agent_id: str
    name: str
    description: str
    role: str
    category: str
    system_instructions: str
    default_model: str
    available_tools: list[str]
    permissions: list[str]
    max_execution_time_seconds: int
    token_budget: int
    evaluation_criteria: list[str]
    capabilities: list[str]
    fallback_agent_id: str | None = None
    independent_evaluator: bool = False
    enabled: bool = True


class FactoryRunCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_name: str = Field(min_length=1, max_length=120)
    request: str = Field(min_length=3, max_length=4000)
    pause_for_prd_review: bool = False
    max_repairs: int = Field(default=2, ge=0, le=5)


class FactoryRunResponse(BaseModel):
    run_id: str
    project_name: str
    request: str
    workspace_path: str
    status: str
    prd: dict[str, Any]
    architecture: dict[str, Any]
    tasks: list[dict[str, Any]]
    test_summary: dict[str, Any] | None = None
    repair_attempts: list[dict[str, Any]] = Field(default_factory=list)
    security_report: dict[str, Any] | None = None
    code_review: dict[str, Any] | None = None
    delivery: dict[str, Any] | None = None
    approval_id: str | None = None
    escalation_reason: str | None = None
    created_at: datetime | None = None
    completed_at: datetime | None = None
