"""Pydantic v2 data models for Nexus OS model evaluations and benchmarks."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class BenchmarkCategory(str, Enum):
    """Required Phase 2 benchmark evaluation categories."""

    CODING = "coding"
    REASONING = "reasoning"
    TOOL_CALLING = "tool_calling"
    STRUCTURED_OUTPUTS = "structured_outputs"
    ERROR_CORRECTION = "error_correction"
    CONTEXT_RETENTION = "context_retention"


class EvalCase(BaseModel):
    """Single deterministic evaluation task within a benchmark suite."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1)
    category: BenchmarkCategory = BenchmarkCategory.REASONING
    title: str = ""
    prompt: str = Field(min_length=1)
    system_prompt: str | None = None
    expected: Any = ""
    expected_schema: dict[str, Any] | None = None
    tools: list[dict[str, Any]] = Field(default_factory=list)
    expected_tool_call: dict[str, Any] | None = None
    test_assertions: list[str] = Field(default_factory=list)
    required_facts: list[str] = Field(default_factory=list)
    evaluation_type: str | None = None
    max_tokens: int = Field(default=1024, ge=1)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class EvaluatorOutcome(BaseModel):
    """Result returned by a deterministic case evaluator."""

    model_config = ConfigDict(extra="forbid")

    passed: bool
    score: float = Field(ge=0.0, le=1.0)
    reason: str = ""
    details: dict[str, Any] = Field(default_factory=dict)


class EvalCaseResult(BaseModel):
    """Execution and scoring outcome for a single benchmark case."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    category: BenchmarkCategory
    passed: bool
    score: float = Field(ge=0.0, le=1.0)
    reason: str = ""
    output_preview: str = ""
    latency_ms: float = Field(default=0.0, ge=0.0)
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0.0)
    error: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class CategoryScore(BaseModel):
    """Aggregated benchmark metrics for a single category."""

    model_config = ConfigDict(extra="forbid")

    category: BenchmarkCategory
    score: float = Field(ge=0.0, le=1.0)
    passed_cases: int = Field(ge=0)
    total_cases: int = Field(ge=0)
    avg_latency_ms: float = Field(default=0.0, ge=0.0)
    total_tokens: int = Field(default=0, ge=0)
    total_cost_usd: float = Field(default=0.0, ge=0.0)
    case_results: list[EvalCaseResult] = Field(default_factory=list)


class BenchmarkSuiteResult(BaseModel):
    """Full structured output of running a benchmark suite against a model."""

    model_config = ConfigDict(extra="forbid")

    suite_name: str
    model_id: str
    overall_score: float = Field(ge=0.0, le=1.0)
    passed_cases: int = Field(ge=0)
    total_cases: int = Field(ge=0)
    avg_latency_ms: float = Field(default=0.0, ge=0.0)
    total_tokens: int = Field(default=0, ge=0)
    total_cost_usd: float = Field(default=0.0, ge=0.0)
    category_scores: dict[BenchmarkCategory, CategoryScore] = Field(default_factory=dict)
    case_results: list[EvalCaseResult] = Field(default_factory=list)
    started_at: datetime = Field(default_factory=utc_now)
    completed_at: datetime = Field(default_factory=utc_now)
    metadata: dict[str, Any] = Field(default_factory=dict)
