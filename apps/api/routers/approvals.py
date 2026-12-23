"""Nexus OS — Human-in-the-Loop Approvals Router (DB-backed)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from auth.dependencies import AuthContext, get_current_auth
    from database import get_db
    from database.models import Approval, utc_now
    from schemas.agents import ApprovalDecisionRequest, ApprovalResponse
    from services.audit import record_audit_log
    from services.events import event_bus
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, get_current_auth
    from apps.api.database import get_db
    from apps.api.database.models import Approval, utc_now
    from apps.api.schemas.agents import ApprovalDecisionRequest, ApprovalResponse
    from apps.api.services.audit import record_audit_log
    from apps.api.services.events import event_bus

router = APIRouter()


class ApprovalCreateRequest(BaseModel):
    action: str = Field(min_length=1, max_length=128)
    resource: str = Field(min_length=1)
    reason: str | None = None
    task_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


def _serialize_approval(item: Approval) -> ApprovalResponse:
    return ApprovalResponse(
        id=str(item.id),
        task_id=str(item.task_id) if item.task_id else None,
        execution_id=str(item.agent_run_id) if item.agent_run_id else None,
        action=item.action,
        resource=item.resource,
        status=item.status,
        reason=item.reason or item.decision_note,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


@router.get("", response_model=list[ApprovalResponse])
@router.get("/", response_model=list[ApprovalResponse], include_in_schema=False)
async def list_approvals(
    status_filter: str | None = Query(default=None, alias="status"),
    _auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[ApprovalResponse]:
    stmt = select(Approval).order_by(Approval.created_at.desc())
    if status_filter:
        stmt = stmt.where(Approval.status == status_filter)
    rows = (await db.execute(stmt)).scalars().all()
    return [_serialize_approval(row) for row in rows]


@router.post("", response_model=ApprovalResponse, status_code=status.HTTP_201_CREATED)
@router.post(
    "/",
    response_model=ApprovalResponse,
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False,
)
async def create_approval(
    payload: ApprovalCreateRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> ApprovalResponse:
    task_uuid: uuid.UUID | None = None
    if payload.task_id:
        try:
            task_uuid = uuid.UUID(payload.task_id)
        except ValueError:
            task_uuid = None

    approval = Approval(
        owner_id=auth.user.id,
        task_id=task_uuid,
        action=payload.action,
        resource=payload.resource,
        reason=payload.reason,
        payload=payload.payload,
        status="pending",
        scope="security",
    )
    db.add(approval)
    await db.flush()
    await record_audit_log(
        db,
        action="approval.create",
        resource=f"approval:{approval.id}",
        actor_id=str(auth.user.id),
        user_id=auth.user.id,
        details={"action": approval.action, "target_resource": approval.resource},
    )
    await event_bus.emit(
        "approval.requested",
        task_id=str(task_uuid) if task_uuid else None,
        payload={
            "approval_id": str(approval.id),
            "action": approval.action,
            "resource": approval.resource,
        },
    )
    return _serialize_approval(approval)


@router.post("/{approval_id}/decide", response_model=ApprovalResponse)
async def decide_approval(
    approval_id: str,
    payload: ApprovalDecisionRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> ApprovalResponse:
    if not auth.user.is_superuser and (auth.user.role or "").lower().strip() != "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only workspace owners or superusers can decide approvals",
        )

    try:
        app_uuid = uuid.UUID(approval_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Approval not found"
        ) from exc

    approval = (
        await db.execute(select(Approval).where(Approval.id == app_uuid))
    ).scalar_one_or_none()
    if approval is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval not found")

    if approval.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Approval '{approval_id}' is already '{approval.status}'",
        )

    approval.status = payload.decision
    approval.decision = payload.decision
    approval.decision_note = payload.reason
    approval.decided_by_id = auth.user.id
    approval.decided_at = utc_now()
    await db.flush()

    await record_audit_log(
        db,
        action="approval.decide",
        resource=f"approval:{approval.id}",
        actor_id=str(auth.user.id),
        decision="allow" if payload.decision == "approved" else "deny",
        user_id=auth.user.id,
        details={"decision": payload.decision, "reason": payload.reason},
    )
    await event_bus.emit(
        "approval.decided",
        task_id=str(approval.task_id) if approval.task_id else None,
        payload={"approval_id": str(approval.id), "decision": payload.decision},
    )
    return _serialize_approval(approval)
