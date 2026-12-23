"""Pydantic v2 schemas for Phase 2 Model Registry, Health, Routing, and Benchmarks."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ModelDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    model_id: str
    provider: str
    display_name: str
    model_name: str
    litellm_model: str = ""
    status: str = "unknown"
    health_status: str = "unknown"
    context_window: int = 128000
    capabilities: list[str] = Field(default_factory=list)
    supports_streaming: bool = True
    supports_vision: bool = False
    supports_structured_output: bool = False
    is_local: bool = False
    enabled: bool = True
    metadata_verified: bool = False
    cost_per_1k_input: float = 0.0
    cost_per_1k_output: float = 0.0
    avg_latency_ms: float | None = None
    error_count: int = 0
    rate_limit_remaining: int | None = None
    last_checked_at: datetime | None = None
    last_error: str | None = None


class ModelDiscoverResponse(BaseModel):
    discovered_count: int
    models: list[ModelDetailResponse] = Field(default_factory=list)


class ModelRouteRequest(BaseModel):
    prompt: str = Field(min_length=1)
    required_capabilities: list[str] = Field(default_factory=list)
    min_context_window: int = Field(default=0, ge=0)
    max_cost_usd: float | None = Field(default=None, ge=0.0)
    preferred_model_id: str | None = None
    agent_id: str | None = None
    project_id: str | None = None
    workflow_id: str | None = None
    require_streaming: bool = False
    require_vision: bool = False
    require_structured_output: bool = False


class ModelRouteResponse(BaseModel):
    selected_model: str
    fallback_chain: list[str] = Field(default_factory=list)
    task_type: str
    reason: str
    estimated_cost_usd: float = 0.0
    budget_allowed: bool = True


class BenchmarkRunRequest(BaseModel):
    model_id: str = Field(min_length=1)
    suite_name: str = "default"
    categories: list[str] | None = None


class BenchmarkCategoryItem(BaseModel):
    category: str
    score: float
    passed_cases: int
    total_cases: int
    avg_latency_ms: float = 0.0
    total_cost_usd: float = 0.0


class BenchmarkRecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    model_id: str
    suite_name: str
    category: str
    score: float
    passed_cases: int
    total_cases: int
    avg_latency_ms: float = 0.0
    total_cost_usd: float = 0.0
    details: dict[str, Any] = Field(default_factory=dict)
    status: str = "completed"
    created_at: datetime | None = None


class BenchmarkRunResponse(BaseModel):
    model_id: str
    suite_name: str
    overall_score: float
    avg_latency_ms: float = 0.0
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    categories: list[BenchmarkCategoryItem] = Field(default_factory=list)
    records: list[BenchmarkRecordResponse] = Field(default_factory=list)
