"""Nexus OS — Multi-trigger durable workflow scheduler (Phase 6 Step 6.6)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from apps.worker.execution.models import TriggerType


class ScheduleSpec(BaseModel):
    """Configuration supporting all 5 workflow trigger types."""

    model_config = ConfigDict(extra="forbid")

    schedule_id: str = Field(default_factory=lambda: f"sch_{uuid4().hex[:10]}")
    workflow_id: str
    workflow_type: str = "scheduled_task"
    trigger_type: TriggerType
    run_at: datetime | None = None  # one_time | time_based
    interval_seconds: int | None = Field(default=None, ge=1)  # repeating
    daily_hour_utc: int | None = Field(default=None, ge=0, le=23)  # time_based
    event_name: str | None = None  # event_based
    depends_on_execution_id: str | None = None  # dependency_based
    enabled: bool = True
    triggered_count: int = 0
    last_triggered_at: datetime | None = None


class WorkflowScheduler:
    """Evaluates one-time, repeating, time-based, event-based, and dependency-based triggers."""

    def __init__(self) -> None:
        self._schedules: dict[str, ScheduleSpec] = {}

    def register(self, spec: ScheduleSpec) -> ScheduleSpec:
        self._schedules[spec.schedule_id] = spec
        return spec

    def list_all(self) -> list[ScheduleSpec]:
        return list(self._schedules.values())

    def evaluate_due(
        self,
        *,
        now: datetime | None = None,
        emitted_events: list[str] | None = None,
        completed_execution_ids: set[str] | None = None,
    ) -> list[ScheduleSpec]:
        """Return every enabled schedule whose trigger condition is satisfied right now."""
        current = now or datetime.now(UTC)
        if current.tzinfo is None:
            current = current.replace(tzinfo=UTC)
        events = set(emitted_events or [])
        completed = completed_execution_ids or set()
        due: list[ScheduleSpec] = []

        for spec in self._schedules.values():
            if not spec.enabled:
                continue
            if spec.trigger_type == TriggerType.ONE_TIME:
                if spec.triggered_count == 0 and spec.run_at is not None:
                    target = spec.run_at if spec.run_at.tzinfo else spec.run_at.replace(tzinfo=UTC)
                    if current >= target:
                        due.append(spec)
            elif spec.trigger_type == TriggerType.REPEATING:
                if spec.interval_seconds is not None:
                    if spec.last_triggered_at is None:
                        due.append(spec)
                    else:
                        last = (
                            spec.last_triggered_at
                            if spec.last_triggered_at.tzinfo
                            else spec.last_triggered_at.replace(tzinfo=UTC)
                        )
                        if current >= last + timedelta(seconds=spec.interval_seconds):
                            due.append(spec)
            elif spec.trigger_type == TriggerType.TIME_BASED:
                if spec.daily_hour_utc is not None and current.hour == spec.daily_hour_utc:
                    if spec.last_triggered_at is None or spec.last_triggered_at.date() < current.date():
                        due.append(spec)
            elif spec.trigger_type == TriggerType.EVENT_BASED:
                if spec.event_name and spec.event_name in events:
                    due.append(spec)
            elif spec.trigger_type == TriggerType.DEPENDENCY_BASED:
                if spec.depends_on_execution_id and spec.depends_on_execution_id in completed:
                    if spec.triggered_count == 0:
                        due.append(spec)
        return due

    def mark_triggered(self, schedule_id: str, *, now: datetime | None = None) -> ScheduleSpec:
        spec = self._schedules[schedule_id]
        current = now or datetime.now(UTC)
        enabled = spec.enabled
        if spec.trigger_type in (TriggerType.ONE_TIME, TriggerType.DEPENDENCY_BASED):
            enabled = False
        updated = spec.model_copy(
            update={
                "triggered_count": spec.triggered_count + 1,
                "last_triggered_at": current,
                "enabled": enabled,
            }
        )
        self._schedules[schedule_id] = updated
        return updated
