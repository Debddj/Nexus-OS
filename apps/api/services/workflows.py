"""Nexus OS — Phase 6 Durable Workflows, Visual Definitions, and Schedules service."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.worker.execution import (
    DEFAULT_SOFTWARE_DEV_STAGES,
    DurableFailureRecord,
    DurableWorkflowEngine,
    DurableWorkflowRecord,
    ScheduleSpec,
    TriggerType,
    WorkflowCategory,
    WorkflowDefinition,
    WorkflowStatus,
)

try:
    from database.models import DurableWorkflow, SavedWorkflow, User, WorkflowSchedule
    from services.events import event_bus
except ImportError:  # pragma: no cover
    from apps.api.database.models import DurableWorkflow, SavedWorkflow, User, WorkflowSchedule
    from apps.api.services.events import event_bus


def _row_to_record(row: DurableWorkflow) -> DurableWorkflowRecord:
    return DurableWorkflowRecord(
        execution_id=row.execution_id,
        workflow_type=row.workflow_type,
        category=WorkflowCategory(row.category),
        owner_id=str(row.owner_id) if row.owner_id else None,
        current_stage=row.current_stage,
        status=WorkflowStatus(row.status),
        progress_pct=float(row.progress_pct),
        started_at=row.started_at or row.created_at,
        updated_at=row.updated_at,
        checkpoint=dict(row.checkpoint_json or {}),
        pending_actions=list(row.pending_actions_json or []),
        completed_actions=list(row.completed_actions_json or []),
        failures=[DurableFailureRecord.model_validate(f) for f in (row.failures_json or [])],
        stage_attempts=dict(row.stage_attempts_json or {}),
        pause_reason=row.pause_reason,
        approval_id=row.approval_id,
        backend=row.backend,
        metadata=dict(row.metadata_json or {}),
    )


class SQLAlchemyDurableStore:
    """PostgreSQL/SQLite-backed DurableStateStore."""

    def __init__(self, db: AsyncSession, *, owner: User | None = None) -> None:
        self.db = db
        self.owner = owner

    async def save(self, record: DurableWorkflowRecord) -> None:
        row = (
            await self.db.execute(
                select(DurableWorkflow).where(DurableWorkflow.execution_id == record.execution_id)
            )
        ).scalar_one_or_none()
        if row is None:
            row = DurableWorkflow(
                owner_id=self.owner.id if self.owner else None,
                execution_id=record.execution_id,
                workflow_type=record.workflow_type,
                category=record.category.value,
                started_at=record.started_at,
                backend=record.backend,
                scope="workflow",
            )
            self.db.add(row)
        row.current_stage = record.current_stage
        row.status = record.status.value
        row.progress_pct = record.progress_pct
        row.checkpoint_json = record.checkpoint
        row.pending_actions_json = record.pending_actions
        row.completed_actions_json = record.completed_actions
        row.failures_json = [f.model_dump(mode="json") for f in record.failures]
        row.stage_attempts_json = record.stage_attempts
        row.pause_reason = record.pause_reason
        row.approval_id = record.approval_id
        row.metadata_json = record.metadata
        await self.db.flush()

    async def get(self, execution_id: str) -> DurableWorkflowRecord | None:
        stmt = select(DurableWorkflow).where(DurableWorkflow.execution_id == execution_id)
        if self.owner is not None:
            stmt = stmt.where(DurableWorkflow.owner_id == self.owner.id)
        row = (await self.db.execute(stmt)).scalar_one_or_none()
        return _row_to_record(row) if row else None

    async def list_by_status(self, statuses: list[WorkflowStatus]) -> list[DurableWorkflowRecord]:
        vals = [s.value for s in statuses]
        stmt = select(DurableWorkflow).where(DurableWorkflow.status.in_(vals))
        if self.owner is not None:
            stmt = stmt.where(DurableWorkflow.owner_id == self.owner.id)
        rows = (await self.db.execute(stmt)).scalars().all()
        return [_row_to_record(r) for r in rows]

    async def list_all(
        self,
        *,
        owner_id: str | None = None,
        limit: int = 50,
    ) -> list[DurableWorkflowRecord]:
        _ = owner_id
        stmt = select(DurableWorkflow).order_by(DurableWorkflow.updated_at.desc()).limit(limit)
        if self.owner is not None:
            stmt = stmt.where(DurableWorkflow.owner_id == self.owner.id)
        rows = (await self.db.execute(stmt)).scalars().all()
        return [_row_to_record(r) for r in rows]


async def _emit_workflow_event(
    event_type: str,
    record: DurableWorkflowRecord,
    payload: dict[str, Any],
) -> None:
    await event_bus.emit(
        event_type,
        task_id=record.execution_id,
        agent_id="ceo_supervisor",
        payload={"execution_id": record.execution_id, "stage": record.current_stage, **payload},
    )


def build_engine(db: AsyncSession, user: User) -> DurableWorkflowEngine:
    return DurableWorkflowEngine(
        store=SQLAlchemyDurableStore(db, owner=user),
        event_callback=_emit_workflow_event,
    )


async def save_visual_workflow(
    db: AsyncSession,
    *,
    user: User,
    definition: WorkflowDefinition,
) -> dict[str, Any]:
    existing = (
        await db.execute(
            select(SavedWorkflow).where(
                SavedWorkflow.workflow_id == definition.workflow_id,
                SavedWorkflow.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        existing = SavedWorkflow(
            owner_id=user.id,
            workflow_id=definition.workflow_id,
            scope="workflow",
        )
        db.add(existing)
    existing.name = definition.name
    existing.description = definition.description
    existing.category = definition.category.value
    existing.definition_json = definition.model_dump(mode="json")
    existing.trigger_type = definition.trigger_type.value
    existing.trigger_config_json = definition.trigger_config
    existing.enabled = definition.enabled
    existing.status = "active" if definition.enabled else "disabled"
    await db.flush()
    return definition.model_dump(mode="json")


async def list_visual_workflows(db: AsyncSession, *, user: User) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(SavedWorkflow)
            .where(SavedWorkflow.owner_id == user.id)
            .order_by(SavedWorkflow.updated_at.desc())
        )
    ).scalars().all()
    return [dict(r.definition_json or {}) for r in rows]


async def create_schedule(
    db: AsyncSession,
    *,
    user: User,
    workflow_id: str,
    workflow_type: str,
    trigger_type: TriggerType,
    config: dict[str, Any],
) -> dict[str, Any]:
    run_at_raw = config.get("run_at")
    spec = ScheduleSpec(
        workflow_id=workflow_id,
        workflow_type=workflow_type,
        trigger_type=trigger_type,
        run_at=datetime.fromisoformat(run_at_raw) if isinstance(run_at_raw, str) else None,
        interval_seconds=config.get("interval_seconds"),
        daily_hour_utc=config.get("daily_hour_utc"),
        event_name=config.get("event_name"),
        depends_on_execution_id=config.get("depends_on_execution_id"),
    )
    row = WorkflowSchedule(
        owner_id=user.id,
        schedule_id=spec.schedule_id,
        workflow_id=spec.workflow_id,
        workflow_type=spec.workflow_type,
        trigger_type=spec.trigger_type.value,
        config_json=config,
        enabled=True,
        status="active",
        scope="workflow",
    )
    db.add(row)
    await db.flush()
    return spec.model_dump(mode="json")


async def list_schedules(db: AsyncSession, *, user: User) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(WorkflowSchedule)
            .where(WorkflowSchedule.owner_id == user.id)
            .order_by(WorkflowSchedule.created_at.desc())
        )
    ).scalars().all()
    return [
        {
            "schedule_id": r.schedule_id,
            "workflow_id": r.workflow_id,
            "workflow_type": r.workflow_type,
            "trigger_type": r.trigger_type,
            "config": r.config_json or {},
            "triggered_count": r.triggered_count,
            "last_triggered_at": r.last_triggered_at,
            "enabled": r.enabled,
            "status": r.status,
        }
        for r in rows
    ]


__all__ = [
    "DEFAULT_SOFTWARE_DEV_STAGES",
    "SQLAlchemyDurableStore",
    "build_engine",
    "create_schedule",
    "list_schedules",
    "list_visual_workflows",
    "save_visual_workflow",
]
