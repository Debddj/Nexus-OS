"""Task orchestration and Central Intelligence exports."""

from dataclasses import dataclass
from typing import Any

from apps.worker.orchestration.checkpointer import (
    CheckpointRecord,
    CheckpointStore,
    InMemoryCheckpointer,
)
from apps.worker.orchestration.context import AssembledContext, ContextAssembler
from apps.worker.orchestration.hitl import (
    HumanResumePayload,
    apply_human_resume,
    build_approval_interrupt,
    build_clarification_interrupt,
    build_escalation_interrupt,
)
from apps.worker.orchestration.intent import IntentClassifier
from apps.worker.orchestration.loops import (
    LoopCheckResult,
    LoopGuard,
    analyze_failure,
    evaluate_execution_outcome,
)


def __getattr__(name: str) -> Any:
    if name == "CentralIntelligence":
        from apps.worker.orchestration.intelligence import CentralIntelligence

        return CentralIntelligence
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


@dataclass
class OrchestrationTask:
    task_id: str
    agent_id: str
    payload: dict
    status: str = "queued"


__all__ = [
    "AssembledContext",
    "CentralIntelligence",
    "CheckpointRecord",
    "CheckpointStore",
    "ContextAssembler",
    "HumanResumePayload",
    "InMemoryCheckpointer",
    "IntentClassifier",
    "LoopCheckResult",
    "LoopGuard",
    "OrchestrationTask",
    "analyze_failure",
    "apply_human_resume",
    "build_approval_interrupt",
    "build_clarification_interrupt",
    "build_escalation_interrupt",
    "evaluate_execution_outcome",
]
