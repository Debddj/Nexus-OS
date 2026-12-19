"""Nexus OS — Unified Execution Result contract (Improvement 1)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ExecutionResult(BaseModel):
    """Standardized result returned by ExecutionManager for every operation."""

    model_config = ConfigDict(extra="forbid")

    request_id: str
    target: str
    operation: str
    status: str  # completed | denied | approval_required | throttled | failed | timed_out
    output: Any = None
    error: str | None = None
    policy_decision: str = "allow"
    resource_decision: str = "allow"
    duration_ms: int = 0
    cost_usd: float = 0.0
    evaluation: dict[str, Any] | None = None
    completed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    metadata: dict[str, Any] = Field(default_factory=dict)
