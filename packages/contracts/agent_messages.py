"""Nexus OS — Structured Agent Communication Contracts (Improvement 4)."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class AgentMessageType(str, Enum):
    TASK_ASSIGNMENT = "task_assignment"
    STATUS_UPDATE = "status_update"
    ARTIFACT_READY = "artifact_ready"
    REVIEW_REQUEST = "review_request"
    REVIEW_REPORT = "review_report"
    ESCALATION = "escalation"
    APPROVAL_REQUEST = "approval_request"
    APPROVAL_DECISION = "approval_decision"


class AgentMessage(BaseModel):
    """Structured inter-agent contract replacing free-form conversational transcripts."""

    model_config = ConfigDict(extra="forbid")

    message_id: str = Field(default_factory=lambda: f"MSG_{uuid4().hex[:8].upper()}")
    sender: str
    recipient: str
    message_type: AgentMessageType
    project_id: str | None = None
    task_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class AgentMessageBus:
    """In-memory inspectable bus for structured AgentMessage exchanges."""

    def __init__(self) -> None:
        self._messages: list[AgentMessage] = []

    def send(self, msg: AgentMessage) -> AgentMessage:
        self._messages.append(msg)
        return msg

    def inbox(self, recipient: str) -> list[AgentMessage]:
        return [m for m in self._messages if m.recipient == recipient]

    def history(
        self,
        *,
        project_id: str | None = None,
        task_id: str | None = None,
    ) -> list[AgentMessage]:
        items = self._messages
        if project_id is not None:
            items = [m for m in items if m.project_id == project_id]
        if task_id is not None:
            items = [m for m in items if m.task_id == task_id]
        return list(items)
