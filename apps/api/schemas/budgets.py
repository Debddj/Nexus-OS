"""Pydantic v2 schemas for Phase 2 multi-scope budgets and model usage."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

BudgetScopeType = Literal["request", "agent", "project", "workflow", "global"]
BudgetPeriod = Literal["per_request", "daily", "monthly", "total"]


class BudgetCreate(BaseModel):
    scope_type: BudgetScopeType
    scope_id: str | None = None
    limit_usd: float = Field(gt=0.0)
    period: BudgetPeriod = "daily"
    hard_limit: bool = True


class BudgetUpdate(BaseModel):
    limit_usd: float | None = Field(default=None, gt=0.0)
    spent_usd: float | None = Field(default=None, ge=0.0)
    period: BudgetPeriod | None = None
    hard_limit: bool | None = None
    status: str | None = None


class BudgetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    scope_type: str
    scope_id: str | None = None
    limit_usd: float
    spent_usd: float
    remaining_usd: float
    utilization_percent: float
    period: str
    hard_limit: bool
    period_start: datetime | None = None
    status: str = "active"
    created_at: datetime | None = None
    updated_at: datetime | None = None


class BudgetCheckRequest(BaseModel):
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    agent_id: str | None = None
    project_id: str | None = None
    workflow_id: str | None = None
    request_id: str | None = None


class BudgetCheckResponse(BaseModel):
    allowed: bool
    reason: str = ""
    blocked_scope: str | None = None
    estimated_cost_usd: float = 0.0
    remaining_by_scope: dict[str, float] = Field(default_factory=dict)


class ModelUsageItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    model_id: str
    provider: str
    request_id: str | None = None
    agent_id: str | None = None
    project_id: str | None = None
    workflow_id: str | None = None
    task_id: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: float | None = None
    fallback_used: bool = False
    error_message: str | None = None
    status: str = "success"
    created_at: datetime | None = None


class ModelUsageSummary(BaseModel):
    total_requests: int = 0
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    by_model: list[dict] = Field(default_factory=list)
    logs: list[ModelUsageItem] = Field(default_factory=list)
