"""Nexus OS — Phase 6 Durable Workflows & Visual Automation Router."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from apps.worker.execution import (
    RESPONSIBILITY_MATRIX,
    TriggerType,
    WorkflowCategory,
    WorkflowDefinition,
    WorkflowStatus,
)

try:
    from auth.dependencies import AuthContext, get_current_auth
    from database import get_db
    from services.workflows import (
        DEFAULT_SOFTWARE_DEV_STAGES,
        SQLAlchemyDurableStore,
        build_engine,
        create_schedule,
        list_schedules,
        list_visual_workflows,
        save_visual_workflow,
    )
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, get_current_auth
    from apps.api.database import get_db
    from apps.api.services.workflows import (
        DEFAULT_SOFTWARE_DEV_STAGES,
        SQLAlchemyDurableStore,
        build_engine,
        create_schedule,
        list_schedules,
        list_visual_workflows,
        save_visual_workflow,
    )

router = APIRouter()


class StartDurableWorkflowRequest(BaseModel):
    workflow_type: str = "software_development"
    category: WorkflowCategory = WorkflowCategory.LONG_RUNNING
    stages: list[str] | None = None
    approval_stages: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ResumeWorkflowRequest(BaseModel):
    approved: bool | None = None
    human_input: dict[str, Any] | None = None


class PauseWorkflowRequest(BaseModel):
    reason: str = "Manual pause requested."


class CreateScheduleRequest(BaseModel):
    workflow_id: str
    workflow_type: str = "scheduled_task"
    trigger_type: TriggerType
    config: dict[str, Any] = Field(default_factory=dict)


@router.get("/meta")
async def workflow_meta(_auth: AuthContext = Depends(get_current_auth)) -> dict[str, Any]:
    """Return workflow categories and Temporal vs LangGraph responsibility ownership."""
    return {
        "categories": [c.value for c in WorkflowCategory],
        "default_stages": DEFAULT_SOFTWARE_DEV_STAGES,
        "responsibility_matrix": RESPONSIBILITY_MATRIX,
    }


@router.post("/executions")
async def start_execution(
    request: StartDurableWorkflowRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    engine = build_engine(db, auth.user)
    rec = await engine.start(
        workflow_type=request.workflow_type,
        stages=request.stages,
        category=request.category,
        owner_id=str(auth.user.id),
        approval_stages=request.approval_stages,
        metadata=request.metadata,
    )
    return rec.model_dump(mode="json")


@router.get("/executions")
async def list_executions(
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    store = SQLAlchemyDurableStore(db, owner=auth.user)
    rows = await store.list_all(limit=limit)
    return [r.model_dump(mode="json") for r in rows]


@router.get("/executions/{execution_id}")
async def get_execution(
    execution_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    store = SQLAlchemyDurableStore(db, owner=auth.user)
    rec = await store.get(execution_id)
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workflow execution not found")
    return rec.model_dump(mode="json")


@router.post("/executions/{execution_id}/pause")
async def pause_execution(
    execution_id: str,
    request: PauseWorkflowRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    engine = build_engine(db, auth.user)
    try:
        rec = await engine.pause(execution_id, reason=request.reason, status=WorkflowStatus.PAUSED_MANUAL)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return rec.model_dump(mode="json")


@router.post("/executions/{execution_id}/resume")
async def resume_execution(
    execution_id: str,
    request: ResumeWorkflowRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    engine = build_engine(db, auth.user)
    try:
        rec = await engine.resume(
            execution_id,
            approved=request.approved,
            human_input=request.human_input,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return rec.model_dump(mode="json")


@router.post("/recover")
async def recover_interrupted(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """Recover all interrupted/shutdown workflows from their saved checkpoints."""
    engine = build_engine(db, auth.user)
    recovered = await engine.recover_interrupted()
    return [r.model_dump(mode="json") for r in recovered]


@router.post("/definitions", status_code=status.HTTP_201_CREATED)
async def save_definition(
    definition: WorkflowDefinition,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await save_visual_workflow(db, user=auth.user, definition=definition)


@router.get("/definitions")
async def list_definitions(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    return await list_visual_workflows(db, user=auth.user)


@router.post("/schedules", status_code=status.HTTP_201_CREATED)
async def register_schedule(
    request: CreateScheduleRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    return await create_schedule(
        db,
        user=auth.user,
        workflow_id=request.workflow_id,
        workflow_type=request.workflow_type,
        trigger_type=request.trigger_type,
        config=request.config,
    )


@router.get("/schedules")
async def get_schedules(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    return await list_schedules(db, user=auth.user)
