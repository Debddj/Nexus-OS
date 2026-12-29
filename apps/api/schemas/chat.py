"""Pydantic v2 schemas for conversations and chat messages."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)
    model_id: str = "claude-sonnet-4"
    conversation_id: str | None = None
    agent_id: str | None = None
    project_id: str | None = None
    title: str | None = None

    @field_validator("message")
    @classmethod
    def _validate_message_content(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Message must contain non-whitespace content")
        return normalized


class ChatResponse(BaseModel):
    conversation_id: str
    message_id: str
    user_message_id: str | None = None
    content: str
    model_id: str
    routed_model_id: str | None = None
    fallback_used: bool = False
    routing_reason: str | None = None
    cost_usd: float = 0.0
    provider_status: str = "ok"
    agent_id: str | None = None
    token_usage: dict[str, Any] = Field(default_factory=dict)


class MessageItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    conversation_id: str
    role: str
    content: str
    model_id: str | None = None
    agent_id: str | None = None
    token_usage: dict[str, Any] | None = None
    created_at: datetime | None = None


class ConversationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    status: str = "active"
    default_model_id: str | None = None
    default_agent_id: str | None = None
    message_count: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ConversationDetail(BaseModel):
    id: str
    title: str
    status: str = "active"
    default_model_id: str | None = None
    default_agent_id: str | None = None
    messages: list[MessageItem] = Field(default_factory=list)
    created_at: datetime | None = None
    updated_at: datetime | None = None
