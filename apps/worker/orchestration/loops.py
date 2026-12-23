"""Nexus OS — Decision loops, guardrails, and failure recovery (Phase 4 Step 4.8)."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict

from apps.worker.graphs.state import (
    EvaluationVerdict,
    NexusState,
    RecoveryStrategy,
)


class LoopCheckResult(BaseModel):
    """Decision returned by LoopGuard before another retry/re-plan iteration."""

    model_config = ConfigDict(extra="forbid")

    allow_continue: bool
    strategy: RecoveryStrategy
    reason: str
    escalate: bool = False


class LoopGuard:
    """Enforces max iterations, max execution time, and max token budget on decision loops."""

    def check(self, state: NexusState, *, now: datetime | None = None) -> LoopCheckResult:
        current_time = now or datetime.now(UTC)
        started = state.started_at
        if started.tzinfo is None:
            started = started.replace(tzinfo=UTC)
        elapsed_seconds = (current_time - started).total_seconds()

        if state.loop_iteration >= state.max_iterations:
            return LoopCheckResult(
                allow_continue=False,
                strategy=RecoveryStrategy.ESCALATE,
                reason=(
                    f"Maximum loop iterations reached "
                    f"({state.loop_iteration}/{state.max_iterations})."
                ),
                escalate=True,
            )

        if elapsed_seconds >= state.max_execution_seconds:
            return LoopCheckResult(
                allow_continue=False,
                strategy=RecoveryStrategy.ESCALATE,
                reason=(
                    f"Maximum execution time exceeded "
                    f"({elapsed_seconds:.1f}s >= {state.max_execution_seconds}s)."
                ),
                escalate=True,
            )

        if state.tokens_used >= state.max_token_budget:
            return LoopCheckResult(
                allow_continue=False,
                strategy=RecoveryStrategy.ESCALATE,
                reason=(
                    f"Maximum token budget exceeded "
                    f"({state.tokens_used} >= {state.max_token_budget})."
                ),
                escalate=True,
            )

        # Progressive recovery strategy: retry -> adjust_plan -> fallback_agent -> escalate
        if state.loop_iteration == 0:
            return LoopCheckResult(
                allow_continue=True,
                strategy=RecoveryStrategy.RETRY,
                reason="Initial transient failure — retrying execution step.",
            )
        if state.loop_iteration == 1:
            return LoopCheckResult(
                allow_continue=True,
                strategy=RecoveryStrategy.ADJUST_PLAN,
                reason="Repeated failure — adjusting execution plan before re-running.",
            )
        return LoopCheckResult(
            allow_continue=True,
            strategy=RecoveryStrategy.FALLBACK_AGENT,
            reason="Multiple failures — delegating to fallback specialist agent.",
        )


def analyze_failure(error: str | None, failed_tasks: list[dict]) -> str:
    """Summarize failure root cause for recovery planning."""
    if error:
        return f"Failure detected: {error}"
    if failed_tasks:
        names = ", ".join(str(t.get("title") or t.get("step_id") or "task") for t in failed_tasks)
        return f"One or more subtasks failed: {names}."
    return "Objective success criteria were not satisfied."


def evaluate_execution_outcome(state: NexusState) -> EvaluationVerdict:
    """Evaluate whether the current execution satisfies objective success criteria."""
    if state.error:
        analysis = analyze_failure(state.error, state.failed_tasks)
        return EvaluationVerdict(
            satisfied=False,
            score=0.0,
            summary="Execution reported an error.",
            missing_criteria=["error_free_execution"],
            failure_analysis=analysis,
            recommended_strategy=RecoveryStrategy.RETRY,
        )

    if state.failed_tasks:
        analysis = analyze_failure(None, state.failed_tasks)
        return EvaluationVerdict(
            satisfied=False,
            score=0.25,
            summary=f"{len(state.failed_tasks)} task(s) failed.",
            missing_criteria=["all_tasks_completed"],
            failure_analysis=analysis,
            recommended_strategy=RecoveryStrategy.ADJUST_PLAN,
        )

    if not state.completed_tasks and state.execution_plan.get("steps"):
        return EvaluationVerdict(
            satisfied=False,
            score=0.1,
            summary="Planned steps did not produce completed tasks.",
            missing_criteria=["tasks_executed"],
            failure_analysis="Execution finished without completing any planned steps.",
            recommended_strategy=RecoveryStrategy.RETRY,
        )

    return EvaluationVerdict(
        satisfied=True,
        score=1.0,
        summary="All planned tasks completed and success criteria satisfied.",
        missing_criteria=[],
        failure_analysis=None,
        recommended_strategy=RecoveryStrategy.NONE,
    )
