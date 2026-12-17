"""Pydantic v2 schemas for Sandbox-backed Terminal Sessions."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class TerminalSessionCreateRequest(BaseModel):
    """Request payload for creating a sandboxed terminal session."""

    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(default="default", min_length=1, max_length=128)
    cols: int = Field(default=80, ge=10, le=500)
    rows: int = Field(default=24, ge=4, le=200)
    timeout_seconds: int | None = Field(default=None, ge=1, le=600)


class TerminalSessionResponse(BaseModel):
    """Metadata and WebSocket connection URI for an active terminal session."""

    session_id: str
    project_id: str
    status: str
    sandbox_id: str | None = None
    ws_url: str
    workdir: str = "/workspace"
    rootless: bool = False
    created_at: datetime | None = None
    expires_at: datetime | None = None
