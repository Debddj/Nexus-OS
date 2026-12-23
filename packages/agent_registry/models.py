"""Nexus OS — Agent Registry Pydantic models (Phase 5 Step 5.1)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AgentCategory(str, Enum):
    """High-level organizational group for an agent."""

    MANAGEMENT = "management"
    DEVELOPMENT = "development"
    QA = "qa"


class RetryPolicy(BaseModel):
    """Structured retry behavior for agent executions."""

    model_config = ConfigDict(extra="forbid")

    max_retries: int = Field(default=2, ge=0, le=10)
    backoff_seconds: float = Field(default=1.0, ge=0.0, le=60.0)
    escalate_on_exhaustion: bool = True


class AgentDefinition(BaseModel):
    """Complete dynamic specification for a Nexus OS agent (Step 5.1)."""

    model_config = ConfigDict(extra="forbid")

    agent_id: str
    name: str
    description: str
    role: str
    category: AgentCategory
    system_instructions: str
    default_model: str = "claude-sonnet-4"
    available_tools: list[str] = Field(default_factory=list)
    permissions: list[str] = Field(default_factory=lambda: ["read"])
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_schema: dict[str, Any] = Field(default_factory=dict)
    max_execution_time_seconds: int = Field(default=300, ge=5, le=3600)
    token_budget: int = Field(default=50000, ge=100)
    retry_policy: RetryPolicy = Field(default_factory=RetryPolicy)
    evaluation_criteria: list[str] = Field(default_factory=list)
    capabilities: list[str] = Field(default_factory=list)
    fallback_agent_id: str | None = None
    independent_evaluator: bool = False
    enabled: bool = True


@dataclass
class AgentEntry:
    """Backward-compatible lightweight agent entry from Phase 0."""

    id: str
    name: str
    role: str
    tools: list[str] = field(default_factory=list)
