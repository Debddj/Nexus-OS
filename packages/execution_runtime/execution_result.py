"""Nexus OS — Unified Execution Result contract (Improvement 1)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ExecutionResult(BaseModel):
    """Standardized result returned by UnifiedExecutionManager for every operation.

    ``status`` answers "did the operation technically execute?" while
    ``evaluation_status`` answers "did it achieve its objective?". Callers such
    as the Supervisor should branch on ``evaluation_status`` / ``recovery_required``
    rather than assuming a ``completed`` execution is acceptable output.
    """

    model_config = ConfigDict(extra="forbid")

    request_id: str
    target: str
    operation: str
    status: str  # completed | denied | approval_required | throttled | failed | timed_out | cancelled
    output: Any = None
    error: str | None = None
    policy_decision: str = "allow"
    resource_decision: str = "allow"
    duration_ms: int = 0
    cost_usd: float = 0.0
    evaluation: dict[str, Any] | None = None
    evaluation_status: str = "not_evaluated"  # passed | failed | not_evaluated
    quality_score: float | None = None
    recovery_required: bool = False
    recovery_recommendation: str | None = None
    correlation_id: str | None = None
    completed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    metadata: dict[str, Any] = Field(default_factory=dict)
