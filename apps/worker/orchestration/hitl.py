"""Nexus OS — Human-in-the-loop (HITL) interrupt & resume models (Phase 4 Step 4.9)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from apps.worker.graphs.state import InterruptRecord, InterruptType, NexusState


class HumanResumePayload(BaseModel):
    """Structured user response resuming a checkpointed clarification or approval interrupt."""

    model_config = ConfigDict(extra="forbid")

    response_type: str = "input"  # input | approval | escalation
    answer: str | None = None
    approved: bool | None = None
    decision_note: str = ""
    selected_option: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


def build_clarification_interrupt(
    *,
    node_name: str,
    question: str,
    options: list[str] | None = None,
    reason: str = "Additional clarification is required before continuing.",
) -> InterruptRecord:
    return InterruptRecord(
        interrupt_type=InterruptType.CLARIFICATION,
        node_name=node_name,
        question=question,
        options=options or [],
        reason=reason,
    )


def build_approval_interrupt(
    *,
    node_name: str,
    question: str,
    approval_id: str | None = None,
    options: list[str] | None = None,
    reason: str = "Sensitive operation requires explicit human approval.",
) -> InterruptRecord:
    return InterruptRecord(
        interrupt_type=InterruptType.APPROVAL,
        node_name=node_name,
        question=question,
        options=options or ["Approve", "Reject"],
        approval_id=approval_id,
        reason=reason,
    )


def build_escalation_interrupt(
    *,
    node_name: str,
    question: str,
    reason: str,
    options: list[str] | None = None,
) -> InterruptRecord:
    return InterruptRecord(
        interrupt_type=InterruptType.ESCALATION,
        node_name=node_name,
        question=question,
        options=options or ["Retry once more", "Abort workflow"],
        reason=reason,
    )


def apply_human_resume(state: NexusState, resume: HumanResumePayload) -> NexusState:
    """Apply a user's HITL decision onto a paused NexusState before resuming."""
    interrupt = state.pending_interrupt or {}
    interrupt_type = str(interrupt.get("interrupt_type") or resume.response_type)
    updates: dict[str, Any] = {
        "human_input": resume.model_dump(mode="json"),
        "pending_interrupt": None,
        "status": "running",
    }

    if interrupt_type == InterruptType.CLARIFICATION.value:
        updates["clarification_required"] = False
        if resume.answer or resume.selected_option:
            combined = resume.answer or resume.selected_option or ""
            updates["metadata"] = {**state.metadata, "clarification_answer": combined}
    elif interrupt_type in (InterruptType.APPROVAL.value, InterruptType.ESCALATION.value):
        option = (resume.selected_option or "").lower()
        if resume.approved is True or option.startswith("approve") or option.startswith("retry"):
            updates["approval_status"] = "approved"
            updates["approval_required"] = False
            updates["error"] = None
            if interrupt_type == InterruptType.ESCALATION.value:
                updates["max_iterations"] = state.max_iterations + 1
        else:
            updates["approval_status"] = "rejected"
            updates["approval_required"] = True

    return state.model_copy(update=updates)
