"""Nexus OS — Automations Router (Protected, DB-backed via Execution records)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from auth.dependencies import AuthContext, get_current_auth
    from database import get_db
    from database.models import Artifact, Execution, utc_now
    from services.events import event_bus
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, get_current_auth
    from apps.api.database import get_db
    from apps.api.database.models import Artifact, Execution, utc_now
    from apps.api.services.events import event_bus

router = APIRouter()


class AutomationCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    trigger_type: str = "manual"
    trigger_config: dict[str, Any] = Field(default_factory=dict)


@router.get("")
@router.get("/", include_in_schema=False)
async def list_automations(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    rows = (
        await db.execute(
            select(Artifact).where(
                Artifact.artifact_type == "automation",
                (Artifact.owner_id == auth.user.id) | (Artifact.owner_id.is_(None)),
            )
        )
    ).scalars().all()
    return [
        {
            "id": str(r.id),
            "name": r.name,
            "status": r.status,
            **(r.metadata_json or {}),
        }
        for r in rows
    ]


@router.post("", status_code=status.HTTP_201_CREATED)
@router.post("/", status_code=status.HTTP_201_CREATED, include_in_schema=False)
async def create_automation(
    payload: AutomationCreateRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    item = Artifact(
        owner_id=auth.user.id,
        name=payload.name,
        artifact_type="automation",
        metadata_json={"trigger_type": payload.trigger_type, "trigger_config": payload.trigger_config},
        status="active",
        scope="workspace",
    )
    db.add(item)
    await db.flush()
    return {"id": str(item.id), "name": item.name, "status": item.status, **(item.metadata_json or {})}


@router.get("/{automation_id}")
async def get_automation(
    automation_id: str,
    _auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    try:
        auto_uuid = uuid.UUID(automation_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found") from exc

    row = (
        await db.execute(
            select(Artifact).where(Artifact.id == auto_uuid, Artifact.artifact_type == "automation")
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")
    return {"id": str(row.id), "name": row.name, "status": row.status, **(row.metadata_json or {})}


@router.post("/{automation_id}/run")
async def run_automation(
    automation_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    try:
        auto_uuid = uuid.UUID(automation_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found") from exc

    row = (
        await db.execute(
            select(Artifact).where(Artifact.id == auto_uuid, Artifact.artifact_type == "automation")
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Automation not found")

    execution = Execution(
        owner_id=auth.user.id,
        execution_type="automation",
        input_payload={"automation_id": str(row.id), "name": row.name},
        started_at=utc_now(),
        status="queued",
        scope="workspace",
    )
    db.add(execution)
    await db.flush()
    await event_bus.emit(
        "automation.triggered",
        payload={"automation_id": str(row.id), "execution_id": str(execution.id)},
    )
    return {"status": "triggered", "execution_id": str(execution.id)}
