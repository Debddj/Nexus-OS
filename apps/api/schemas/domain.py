"""Pydantic v2 schemas for models and dashboards and memory and settings."""

from typing import Any

from pydantic import BaseModel, Field


class ModelInfo(BaseModel):
    id: str
    provider: str
    display_name: str
    status: str
    context_window: int
    capabilities: list[str] = Field(default_factory=list)
    cost_per_1k_input: float = 0.0
    cost_per_1k_output: float = 0.0
    is_local: bool = False


class ModelTestResponse(BaseModel):
    model_id: str
    status: str
    health_status: str = "unknown"
    latency_ms: float | None = None
    error_count: int = 0
    last_error: str | None = None


class MetricsSummaryResponse(BaseModel):
    cpu_percent: float = 0.0
    memory_percent: float = 0.0
    gpu_percent: float | None = None
    active_agents: int = 0
    total_agents: int = 0
    total_projects: int = 0
    total_tasks: int = 0
    total_conversations: int = 0
    pending_approvals: int = 0
    total_tokens_today: int = 0
    total_cost_today: float = 0.0
    requests_today: int = 0
    avg_latency_ms: int = 0
    memory_count: int = 0


class UsageMetricsResponse(BaseModel):
    data: list[dict[str, Any]] = Field(default_factory=list)


class MemorySearchRequest(BaseModel):
    query: str
    type: str | None = None
    limit: int = Field(default=10, ge=1, le=100)


class MemoryCreateRequest(BaseModel):
    content: str = Field(min_length=1)
    type: str = "semantic"
    tags: list[str] = Field(default_factory=list)


class SettingsResponse(BaseModel):
    default_model: str = "claude-sonnet-4"
    default_workspace: str = "engineering"
    temperature: float = 0.7
    admin_email: str | None = None
    session_ttl_hours: int = 24


class SettingsUpdateRequest(BaseModel):
    default_model: str | None = None
    default_workspace: str | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
