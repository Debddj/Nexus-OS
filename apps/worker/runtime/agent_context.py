"""Nexus OS — Agent runtime context container (Phase 5.5 Stage 1)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AgentRuntimeContext(BaseModel):
    """Scoped runtime context supplied to a single dynamic agent invocation."""

    model_config = ConfigDict(extra="forbid")

    run_id: str | None = None
    task_id: str | None = None
    project_name: str = ""
    workspace_path: str | None = None
    objective: str
    repository_summary: dict[str, Any] = Field(default_factory=dict)
    relevant_files: list[dict[str, Any]] = Field(default_factory=list)
    prior_outputs: dict[str, Any] = Field(default_factory=dict)
    available_tools: list[str] = Field(default_factory=list)
    permission_ceiling: str = "workspace_write"
    max_tokens: int = Field(default=4096, ge=64)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    metadata: dict[str, Any] = Field(default_factory=dict)
