"""Pydantic v2 schemas for models and dashboards and memory and settings."""

from datetime import datetime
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
    query: str = ""
    type: str | None = None
    limit: int = Field(default=10, ge=1, le=100)
    offset: int = Field(default=0, ge=0)
    project_id: str | None = None
    scope: str | None = None
    tags: list[str] = Field(default_factory=list)
    statuses: list[str] | None = None
    min_score: float | None = Field(default=None, ge=0.0, le=1.0)
    include_pending: bool = False
    record_access: bool | None = None


class MemoryCreateRequest(BaseModel):
    content: str = Field(min_length=1)
    type: str = "semantic"
    tags: list[str] = Field(default_factory=list)
    project_id: str | None = None
    scope: str | None = None
    source_type: str = "user"
    source_id: str | None = None
    importance: float | None = Field(default=None, ge=0.0, le=1.0)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    summary: str = ""
    structured_data: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)
    expiration_at: datetime | None = None
    title: str = ""
    excerpt: str = ""


class MemoryUpdateRequest(BaseModel):
    content: str | None = None
    type: str | None = None
    memory_type: str | None = None
    tags: list[str] | None = None
    project_id: str | None = None
    scope: str | None = None
    source_type: str | None = None
    source_id: str | None = None
    importance: float | None = Field(default=None, ge=0.0, le=1.0)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    summary: str | None = None
    structured_data: dict[str, Any] | None = None
    metadata: dict[str, Any] | None = None
    status: str | None = None
    approval_status: str | None = None
    expiration_at: datetime | None = None


class MemorySettingsUpdateRequest(BaseModel):
    auto_capture_enabled: bool | None = None
    approval_required: bool | None = None
    approval_importance_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    auto_capture_types: list[str] | None = None
    min_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    max_memories_per_extraction: int | None = Field(default=None, ge=1, le=50)
    retention_days: int | None = Field(default=None, ge=1)
    consolidation_enabled: bool | None = None
    duplicate_threshold: float | None = Field(default=None, ge=0.5, le=1.0)
    contradiction_threshold: float | None = Field(default=None, ge=0.2, le=1.0)
    contradiction_importance_threshold: float | None = Field(default=None, ge=0.0, le=1.0)


class MemoryConsolidationRequest(BaseModel):
    apply: bool = True


class MemoryContradictionResolveRequest(BaseModel):
    resolution: str = Field(min_length=1)
    chosen_memory_id: str | None = None


class MemoryProjectSyncRequest(BaseModel):
    knowledge: dict[str, Any] | None = None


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
