"""Nexus OS — Unified Execution Runtime context (Improvement 1)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ExecutionContext(BaseModel):
    """Shared context passed through the unified execution runtime for every subsystem."""

    model_config = ConfigDict(extra="forbid")

    user_id: str | None = None
    project_id: str | None = None
    task_id: str | None = None
    agent_id: str = "system"
    workspace_path: str | None = None
    permission_level: str = "workspace_write"  # read | workspace_write | sensitive
    model_budget_remaining_usd: float | None = None
    sandbox_id: str | None = None
    trace_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
