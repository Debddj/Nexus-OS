"""Nexus OS — Phase 5 Software Factory API service."""

from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.worker.workflows.artifacts import ProductRequirementsDoc
from apps.worker.workflows.software_factory import FactoryRunResult, SoftwareFactoryRunner
from packages.agent_registry import build_default_registry

try:
    from config import settings
    from database.models import Approval, FactoryRun, User
    from services.audit import record_audit_log
    from services.events import event_bus
except ImportError:  # pragma: no cover
    from apps.api.config import settings
    from apps.api.database.models import Approval, FactoryRun, User
    from apps.api.services.audit import record_audit_log
    from apps.api.services.events import event_bus

_registry = build_default_registry()


def _safe_slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or f"project-{uuid.uuid4().hex[:6]}"


def get_factory_registry():
    return _registry


def _serialize_run(row: FactoryRun) -> dict[str, Any]:
    return {
        "run_id": row.run_id,
        "project_name": row.project_name,
        "request": row.request_text,
        "workspace_path": row.workspace_path,
        "status": row.status,
        "prd": row.prd_json or {},
        "architecture": row.architecture_json or {},
        "tasks": row.tasks_json or [],
        "test_summary": row.test_summary_json,
        "repair_attempts": row.repair_attempts_json or [],
        "security_report": row.security_report_json,
        "code_review": row.code_review_json,
        "delivery": row.delivery_json,
        "approval_id": row.approval_id,
        "escalation_reason": row.escalation_reason,
        "created_at": row.created_at,
        "completed_at": row.completed_at,
    }


async def _emit_factory_event(event_type: str, payload: dict[str, Any]) -> None:
    await event_bus.emit(
        event_type,
        task_id=str(payload.get("run_id") or "") or None,
        agent_id="ceo_supervisor",
        payload=payload,
    )


async def _persist_result(
    db: AsyncSession,
    *,
    user: User,
    result: FactoryRunResult,
    existing: FactoryRun | None = None,
) -> FactoryRun:
    approval_id = existing.approval_id if existing else None
    if result.delivery and result.delivery.preview_ready and approval_id is None:
        approval = Approval(
            owner_id=user.id,
            action="factory:deploy_preview",
            resource=f"factory:{result.run_id}",
            reason=f"Deployment approval required for '{result.project_name}' preview package.",
            payload={"run_id": result.run_id, "project_name": result.project_name},
            decision="pending",
            status="pending",
            scope="factory",
        )
        db.add(approval)
        await db.flush()
        approval_id = str(approval.id)

    row = existing or FactoryRun(
        owner_id=user.id,
        run_id=result.run_id,
        project_name=result.project_name,
        request_text=result.request,
        workspace_path=result.workspace_path,
        scope="factory",
    )
    row.prd_json = result.prd.model_dump(mode="json")
    row.architecture_json = result.architecture.model_dump(mode="json")
    row.tasks_json = [t.model_dump(mode="json") for t in result.tasks]
    row.test_summary_json = (
        result.test_summary.model_dump(mode="json") if result.test_summary else None
    )
    row.repair_attempts_json = [r.model_dump(mode="json") for r in result.repair_attempts]
    row.security_report_json = (
        result.security_report.model_dump(mode="json") if result.security_report else None
    )
    row.code_review_json = (
        result.code_review.model_dump(mode="json") if result.code_review else None
    )
    row.delivery_json = result.delivery.model_dump(mode="json") if result.delivery else None
    row.approval_id = approval_id
    row.escalation_reason = result.escalation_reason
    row.status = result.status
    row.completed_at = result.completed_at
    if existing is None:
        db.add(row)
    await db.flush()
    return row


async def start_factory_run(
    db: AsyncSession,
    *,
    user: User,
    project_name: str,
    request: str,
    pause_for_prd_review: bool = False,
    max_repairs: int = 2,
    workspaces_root: Path | None = None,
) -> dict[str, Any]:
    root = (workspaces_root or Path(settings.NEXUS_WORKSPACES_ROOT)).resolve()
    workspace = root / f"{_safe_slug(project_name)}-{uuid.uuid4().hex[:6]}"
    runner = SoftwareFactoryRunner(
        registry=_registry,
        event_callback=_emit_factory_event,
        max_repairs=max_repairs,
    )
    result = await runner.run(
        project_name=project_name,
        request=request,
        workspace_path=workspace,
        pause_for_prd_review=pause_for_prd_review,
    )
    row = await _persist_result(db, user=user, result=result)
    await record_audit_log(
        db,
        action="factory.run",
        resource=f"factory:{row.run_id}",
        actor_id=str(user.id),
        user_id=user.id,
        decision="allow",
        details={"project_name": project_name, "status": row.status},
    )
    return _serialize_run(row)


async def approve_prd_and_continue(
    db: AsyncSession,
    *,
    user: User,
    run_id: str,
) -> dict[str, Any] | None:
    row = (
        await db.execute(
            select(FactoryRun).where(FactoryRun.run_id == run_id, FactoryRun.owner_id == user.id)
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    if row.status != "awaiting_prd_review":
        raise ValueError(f"Factory run '{run_id}' is in status '{row.status}', not awaiting_prd_review.")

    prd = ProductRequirementsDoc.model_validate(row.prd_json).model_copy(update={"approved": True})
    runner = SoftwareFactoryRunner(
        registry=_registry,
        event_callback=_emit_factory_event,
    )
    result = await runner.run(
        project_name=row.project_name,
        request=row.request_text,
        workspace_path=Path(row.workspace_path),
        pause_for_prd_review=False,
        prd_override=prd,
    )
    updated = await _persist_result(db, user=user, result=result, existing=row)
    await record_audit_log(
        db,
        action="factory.prd_approved",
        resource=f"factory:{row.run_id}",
        actor_id=str(user.id),
        user_id=user.id,
        decision="allow",
        details={"status": updated.status},
    )
    return _serialize_run(updated)


async def list_factory_runs(
    db: AsyncSession,
    *,
    user: User,
    limit: int = 50,
) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(FactoryRun)
            .where(FactoryRun.owner_id == user.id)
            .order_by(FactoryRun.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    return [_serialize_run(r) for r in rows]


async def get_factory_run(
    db: AsyncSession,
    *,
    user: User,
    run_id: str,
) -> dict[str, Any] | None:
    row = (
        await db.execute(
            select(FactoryRun).where(FactoryRun.run_id == run_id, FactoryRun.owner_id == user.id)
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    return _serialize_run(row)
