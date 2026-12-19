"""LangGraph state and orchestration graph definitions for Nexus OS."""

from typing import Any, TypedDict

from apps.worker.graphs.state import (
    AutonomyLevel,
    EvaluationVerdict,
    ExecutionPlan,
    IntentCategory,
    IntentResult,
    InterruptRecord,
    InterruptType,
    NexusState,
    NodeHistoryEntry,
    PlanStep,
    RecoveryStrategy,
    RequestSource,
)


def __getattr__(name: str) -> Any:
    if name in ("LANGGRAPH_AVAILABLE", "NexusOrchestrationGraph"):
        from apps.worker.graphs import nexus_graph

        return getattr(nexus_graph, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class AgentGraphState(TypedDict, total=False):
    messages: list[dict]
    active_agent: str
    step_count: int


__all__ = [
    "LANGGRAPH_AVAILABLE",
    "AgentGraphState",
    "AutonomyLevel",
    "EvaluationVerdict",
    "ExecutionPlan",
    "IntentCategory",
    "IntentResult",
    "InterruptRecord",
    "InterruptType",
    "NexusOrchestrationGraph",
    "NexusState",
    "NodeHistoryEntry",
    "PlanStep",
    "RecoveryStrategy",
    "RequestSource",
]
