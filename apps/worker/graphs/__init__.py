"""LangGraph state and graph builder definitions for Nexus OS."""

from typing import TypedDict


class AgentGraphState(TypedDict, total=False):
    messages: list[dict]
    active_agent: str
    step_count: int
