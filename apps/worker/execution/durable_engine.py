"""Nexus OS — Durable Workflow Engine with Temporal adapter boundary (Steps 6.2–6.4)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from apps.worker.execution.models import (
    DurableFailureRecord,
    DurableWorkflowRecord,
    WorkflowCategory,
    WorkflowStatus,
    utc_now,
)
from apps.worker.execution.recovery import build_recovery_plan

StageRunnerFn = Callable[[str, DurableWorkflowRecord], Awaitable[dict[str, Any]]]
DurableEventFn = Callable[[str, DurableWorkflowRecord, dict[str, Any]], Awaitable[None]]

DEFAULT_SOFTWARE_DEV_STAGES: list[str] = [
    "requirement_analysis",
    "architecture",
    "planning",
    "development",
    "testing",
    "review",
]


class DurableStateStore(Protocol):
    """Persistent backing store for DurableWorkflowRecord instances."""

    async def save(self, record: DurableWorkflowRecord) -> None: ...

    async def get(self, execution_id: str) -> DurableWorkflowRecord | None: ...

    async def list_by_status(self, statuses: list[WorkflowStatus]) -> list[DurableWorkflowRecord]: ...

    async def list_all(self, *, owner_id: str | None = None, limit: int = 50) -> list[DurableWorkflowRecord]: ...


class TemporalAdapter(Protocol):
    """Boundary interface allowing live Temporal worker integration without redesign."""

    async def start_workflow(self, record: DurableWorkflowRecord) -> str: ...

    async def signal_resume(self, execution_id: str, payload: dict[str, Any]) -> None: ...

    async def signal_pause(self, execution_id: str, reason: str) -> None: ...


class InMemoryDurableStore:
    """In-memory DurableStateStore used for unit tests and dry runs."""

    def __init__(self) -> None:
        self._records: dict[str, DurableWorkflowRecord] = {}

    async def save(self, record: DurableWorkflowRecord) -> None:
        self._records[record.execution_id] = record.model_copy(deep=True)

    async def get(self, execution_id: str) -> DurableWorkflowRecord | None:
        rec = self._records.get(execution_id)
        return rec.model_copy(deep=True) if rec else None

    async def list_by_status(self, statuses: list[WorkflowStatus]) -> list[DurableWorkflowRecord]:
        allowed = set(statuses)
        return [r.model_copy(deep=True) for r in self._records.values() if r.status in allowed]

    async def list_all(self, *, owner_id: str | None = None, limit: int = 50) -> list[DurableWorkflowRecord]:
        items = list(self._records.values())
        if owner_id is not None:
            items = [r for r in items if r.owner_id == owner_id]
        items.sort(key=lambda r: r.updated_at, reverse=True)
        return [r.model_copy(deep=True) for r in items[:limit]]


async def _default_stage_runner(stage: str, record: DurableWorkflowRecord) -> dict[str, Any]:
    return {
        "stage": stage,
        "engine": "langgraph",
        "summary": f"Completed LangGraph stage '{stage}' for '{record.workflow_type}'.",
    }


class DurableWorkflowEngine:
    """Manages durable stage progression, checkpoints, pause/resume, retries, and crash recovery."""

    def __init__(
        self,
        *,
        store: DurableStateStore | None = None,
        stage_runner: StageRunnerFn | None = None,
        event_callback: DurableEventFn | None = None,
        max_stage_retries: int = 2,
        temporal_adapter: TemporalAdapter | None = None,
    ) -> None:
        self.store = store or InMemoryDurableStore()
        self.stage_runner = stage_runner or _default_stage_runner
        self.event_callback = event_callback
        self.max_stage_retries = max_stage_retries
        self.temporal_adapter = temporal_adapter

    @property
    def backend_name(self) -> str:
        return "temporal" if self.temporal_adapter is not None else "durable_db"

    async def _emit(
        self,
        event_type: str,
        record: DurableWorkflowRecord,
        payload: dict[str, Any] | None = None,
    ) -> None:
        if self.event_callback is not None:
            await self.event_callback(event_type, record, payload or {})

    async def _save(self, record: DurableWorkflowRecord) -> DurableWorkflowRecord:
        updated = record.model_copy(update={"updated_at": utc_now()})
        await self.store.save(updated)
        return updated

    async def start(
        self,
        *,
        workflow_type: str = "software_development",
        stages: list[str] | None = None,
        category: WorkflowCategory = WorkflowCategory.LONG_RUNNING,
        owner_id: str | None = None,
        approval_stages: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        execution_id: str | None = None,
    ) -> DurableWorkflowRecord:
        plan = list(stages or DEFAULT_SOFTWARE_DEV_STAGES)
        kwargs: dict[str, Any] = {
            "workflow_type": workflow_type,
            "category": category,
            "owner_id": owner_id,
            "current_stage": plan[0] if plan else "complete",
            "status": WorkflowStatus.RUNNING,
            "progress_pct": 0.0,
            "pending_actions": plan,
            "completed_actions": [],
            "checkpoint": {"stage_outputs": {}, "approval_stages": list(approval_stages or [])},
            "backend": self.backend_name,
            "metadata": dict(metadata or {}),
        }
        if execution_id:
            kwargs["execution_id"] = execution_id

        record = DurableWorkflowRecord(**kwargs)
        record = await self._save(record)
        await self._emit("workflow.started", record, {"stages": plan})

        if self.temporal_adapter is not None:
            await self.temporal_adapter.start_workflow(record)

        return await self._drive(record)

    async def _drive(self, record: DurableWorkflowRecord) -> DurableWorkflowRecord:
        total = max(1, len(record.completed_actions) + len(record.pending_actions))
        approval_stages = set(record.checkpoint.get("approval_stages") or [])
        approved_stages = set(record.checkpoint.get("approved_stages") or [])

        while record.pending_actions:
            # Re-read store to respect concurrent manual pause / shutdown signals
            latest = await self.store.get(record.execution_id)
            if latest is not None and latest.status in (
                WorkflowStatus.PAUSED_MANUAL,
                WorkflowStatus.PAUSED_SHUTDOWN,
                WorkflowStatus.CANCELLED,
            ):
                return latest

            stage = record.pending_actions[0]
            record = await self._save(
                record.model_copy(update={"current_stage": stage, "status": WorkflowStatus.RUNNING})
            )

            # Approval gate pause before executing sensitive stage
            if stage in approval_stages and stage not in approved_stages:
                record = await self._save(
                    record.model_copy(
                        update={
                            "status": WorkflowStatus.PAUSED_APPROVAL,
                            "pause_reason": f"Approval required before stage '{stage}'.",
                        }
                    )
                )
                await self._emit("workflow.paused", record, {"reason": record.pause_reason, "stage": stage})
                return record

            attempts = dict(record.stage_attempts)
            attempt = attempts.get(stage, 0) + 1
            attempts[stage] = attempt
            record = await self._save(record.model_copy(update={"stage_attempts": attempts}))

            try:
                stage_output = await self.stage_runner(stage, record)
            except Exception as exc:
                plan = build_recovery_plan(exc, attempt=attempt)
                failures = [
                    *record.failures,
                    DurableFailureRecord(
                        stage=stage,
                        error_type=plan.error_type.value,
                        message=str(exc),
                        recovery_action=plan.action.value,
                        attempt=attempt,
                    ),
                ]
                checkpoint = {
                    **record.checkpoint,
                    "last_recovery": plan.model_dump(mode="json"),
                }
                if plan.pause_status is not None:
                    record = await self._save(
                        record.model_copy(
                            update={
                                "status": plan.pause_status,
                                "failures": failures,
                                "checkpoint": checkpoint,
                                "pause_reason": plan.hint,
                            }
                        )
                    )
                    await self._emit("workflow.paused", record, {"stage": stage, "recovery": plan.model_dump(mode="json")})
                    return record

                if plan.retryable and attempt <= self.max_stage_retries:
                    record = await self._save(
                        record.model_copy(
                            update={
                                "failures": failures,
                                "checkpoint": checkpoint,
                            }
                        )
                    )
                    await self._emit("workflow.retrying", record, {"stage": stage, "attempt": attempt, "action": plan.action.value})
                    continue

                record = await self._save(
                    record.model_copy(
                        update={
                            "status": WorkflowStatus.PAUSED_ERROR,
                            "failures": failures,
                            "checkpoint": checkpoint,
                            "pause_reason": f"Stage '{stage}' exhausted retries ({attempt}): {exc}",
                        }
                    )
                )
                await self._emit("workflow.paused", record, {"stage": stage, "reason": record.pause_reason})
                return record

            # Stage succeeded — persist checkpoint before moving forward
            completed = [*record.completed_actions, stage]
            pending = record.pending_actions[1:]
            stage_outputs = {**(record.checkpoint.get("stage_outputs") or {}), stage: stage_output}
            progress = round((len(completed) / total) * 100.0, 1)
            checkpoint = {**record.checkpoint, "stage_outputs": stage_outputs}
            record = await self._save(
                record.model_copy(
                    update={
                        "completed_actions": completed,
                        "pending_actions": pending,
                        "progress_pct": progress,
                        "checkpoint": checkpoint,
                        "pause_reason": None,
                        "current_stage": pending[0] if pending else "completed",
                    }
                )
            )
            await self._emit("workflow.stage_completed", record, {"stage": stage, "progress_pct": progress})

        record = await self._save(
            record.model_copy(
                update={
                    "status": WorkflowStatus.COMPLETED,
                    "progress_pct": 100.0,
                    "current_stage": "completed",
                    "pause_reason": None,
                }
            )
        )
        await self._emit("workflow.completed", record, {"progress_pct": 100.0})
        return record

    async def pause(
        self,
        execution_id: str,
        *,
        reason: str = "Manual pause requested.",
        status: WorkflowStatus = WorkflowStatus.PAUSED_MANUAL,
    ) -> DurableWorkflowRecord:
        record = await self.store.get(execution_id)
        if record is None:
            raise ValueError(f"Workflow execution '{execution_id}' not found.")
        if record.status in (WorkflowStatus.COMPLETED, WorkflowStatus.CANCELLED):
            raise ValueError(f"Cannot pause workflow in terminal status '{record.status.value}'.")
        updated = await self._save(
            record.model_copy(update={"status": status, "pause_reason": reason})
        )
        if self.temporal_adapter is not None:
            await self.temporal_adapter.signal_pause(execution_id, reason)
        await self._emit("workflow.paused", updated, {"reason": reason})
        return updated

    async def resume(
        self,
        execution_id: str,
        *,
        approved: bool | None = None,
        human_input: dict[str, Any] | None = None,
    ) -> DurableWorkflowRecord:
        record = await self.store.get(execution_id)
        if record is None:
            raise ValueError(f"Workflow execution '{execution_id}' not found.")
        if record.status in (WorkflowStatus.COMPLETED, WorkflowStatus.CANCELLED):
            raise ValueError(f"Workflow '{execution_id}' is already '{record.status.value}'.")

        checkpoint = dict(record.checkpoint)
        if approved is False:
            cancelled = await self._save(
                record.model_copy(
                    update={
                        "status": WorkflowStatus.CANCELLED,
                        "pause_reason": "Approval denied by reviewer.",
                    }
                )
            )
            await self._emit("workflow.cancelled", cancelled, {})
            return cancelled

        if approved is True and record.current_stage:
            approved_stages = list(checkpoint.get("approved_stages") or [])
            if record.current_stage not in approved_stages:
                approved_stages.append(record.current_stage)
            checkpoint["approved_stages"] = approved_stages

        if human_input:
            checkpoint["human_input"] = human_input

        # Reset retry counter for current stage when explicitly resumed from error pause
        attempts = dict(record.stage_attempts)
        if record.status == WorkflowStatus.PAUSED_ERROR and record.current_stage in attempts:
            attempts[record.current_stage] = 0

        resumed = await self._save(
            record.model_copy(
                update={
                    "status": WorkflowStatus.RUNNING,
                    "checkpoint": checkpoint,
                    "stage_attempts": attempts,
                    "pause_reason": None,
                }
            )
        )
        if self.temporal_adapter is not None:
            await self.temporal_adapter.signal_resume(execution_id, checkpoint)
        await self._emit("workflow.resumed", resumed, {"stage": resumed.current_stage})
        return await self._drive(resumed)

    async def recover_interrupted(self) -> list[DurableWorkflowRecord]:
        """Recover workflows left in RUNNING or PAUSED_SHUTDOWN after a simulated restart."""
        stuck = await self.store.list_by_status(
            [WorkflowStatus.RUNNING, WorkflowStatus.PAUSED_SHUTDOWN]
        )
        recovered: list[DurableWorkflowRecord] = []
        for rec in stuck:
            recovered.append(await self.resume(rec.execution_id))
        return recovered
