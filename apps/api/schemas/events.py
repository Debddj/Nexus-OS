"""Pydantic v2 schemas for real-time events."""

from typing import Any

from pydantic import BaseModel, Field

from packages.contracts import RealtimeEvent


class EventPublishRequest(BaseModel):
    event_type: str = Field(min_length=1)
    task_id: str | None = None
    agent_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class EventListResponse(BaseModel):
    events: list[RealtimeEvent] = Field(default_factory=list)
    total: int = 0
