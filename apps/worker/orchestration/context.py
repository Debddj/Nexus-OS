"""Nexus OS — Context assembler retrieving scoped slices instead of full DB dumps (Step 4.3)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AssembledContext(BaseModel):
    """Scoped context slice supplied to the Supervisor and specialized agents."""

    model_config = ConfigDict(extra="forbid")

    conversation: list[dict[str, Any]] = Field(default_factory=list)
    memories: list[dict[str, Any]] = Field(default_factory=list)
    project: dict[str, Any] | None = None
    recent_executions: list[dict[str, Any]] = Field(default_factory=list)
    available_models: list[dict[str, Any]] = Field(default_factory=list)
    available_tools: list[dict[str, Any]] = Field(default_factory=list)
    permissions: dict[str, Any] = Field(default_factory=dict)
    item_counts: dict[str, int] = Field(default_factory=dict)


ContextProviderFn = Callable[
    [str, str | None, str | None, str | None],
    Awaitable[dict[str, Any]],
]


class ContextAssembler:
    """Assembles bounded, relevant context for a single orchestration request."""

    def __init__(
        self,
        *,
        provider: ContextProviderFn | None = None,
        max_conversation_messages: int = 8,
        max_memories: int = 5,
        max_recent_executions: int = 5,
        max_models: int = 12,
        max_tools: int = 12,
    ) -> None:
        self._provider = provider
        self.max_conversation_messages = max_conversation_messages
        self.max_memories = max_memories
        self.max_recent_executions = max_recent_executions
        self.max_models = max_models
        self.max_tools = max_tools

    async def assemble(
        self,
        *,
        user_request: str,
        conversation_id: str | None = None,
        project_id: str | None = None,
        user_id: str | None = None,
        base_context: dict[str, Any] | None = None,
    ) -> AssembledContext:
        raw: dict[str, Any] = {}
        if self._provider is not None:
            raw = await self._provider(user_request, conversation_id, project_id, user_id)
        merged = {**(raw or {}), **(base_context or {})}

        conversation = list(merged.get("conversation") or [])[-self.max_conversation_messages :]
        memories = list(merged.get("memories") or [])[: self.max_memories]
        recent_executions = list(merged.get("recent_executions") or [])[
            : self.max_recent_executions
        ]
        available_models = list(merged.get("available_models") or [])[: self.max_models]
        available_tools = list(merged.get("available_tools") or [])[: self.max_tools]
        project = merged.get("project") if isinstance(merged.get("project"), dict) else None
        permissions = (
            dict(merged.get("permissions")) if isinstance(merged.get("permissions"), dict) else {}
        )

        return AssembledContext(
            conversation=conversation,
            memories=memories,
            project=project,
            recent_executions=recent_executions,
            available_models=available_models,
            available_tools=available_tools,
            permissions=permissions,
            item_counts={
                "conversation": len(conversation),
                "memories": len(memories),
                "recent_executions": len(recent_executions),
                "available_models": len(available_models),
                "available_tools": len(available_tools),
            },
        )
