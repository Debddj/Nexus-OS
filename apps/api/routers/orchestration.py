"""Nexus OS — Orchestration & Central Intelligence Router (Phase 4)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from apps.worker.orchestration.hitl import HumanResumePayload
from apps.worker.orchestration.intent import IntentClassifier

try:
    from auth.dependencies import AuthContext, get_current_auth
    from database import get_db
    from schemas.orchestration import (
        IntentClassifyRequest,
        IntentClassifyResponse,
        OrchestrationCheckpointResponse,
        OrchestrationResumeRequest,
        OrchestrationRunRequest,
        OrchestrationRunResponse,
    )
    from services.orchestration import (
        get_orchestration_run,
        list_orchestration_checkpoints,
        list_orchestration_runs,
        resume_orchestration_run,
        start_orchestration_run,
    )
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, get_current_auth
    from apps.api.database import get_db
    from apps.api.schemas.orchestration import (
        IntentClassifyRequest,
        IntentClassifyResponse,
        OrchestrationCheckpointResponse,
        OrchestrationResumeRequest,
        OrchestrationRunRequest,
        OrchestrationRunResponse,
    )
    from apps.api.services.orchestration import (
        get_orchestration_run,
        list_orchestration_checkpoints,
        list_orchestration_runs,
        resume_orchestration_run,
        start_orchestration_run,
    )

router = APIRouter()
_classifier = IntentClassifier()


@router.post("/classify", response_model=IntentClassifyResponse)
async def classify_intent(
    request: IntentClassifyRequest,
    _auth: AuthContext = Depends(get_current_auth),
) -> IntentClassifyResponse:
    """Classify user intent, autonomy level, and required permission tier."""
    res = _classifier.classify(request.text)
    return IntentClassifyResponse(**res.model_dump(mode="json"))


@router.post("/runs", response_model=OrchestrationRunResponse)
async def create_orchestration_run(
    request: OrchestrationRunRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> OrchestrationRunResponse | JSONResponse:
    """Start a Central Intelligence orchestration run backed by persistent checkpoints."""
    result = await start_orchestration_run(
        db,
        user=auth.user,
        user_request=request.user_request,
        source=request.source,
        thread_id=request.thread_id,
        conversation_id=request.conversation_id,
        project_id=request.project_id,
        max_iterations=request.max_iterations,
        max_execution_seconds=request.max_execution_seconds,
        max_token_budget=request.max_token_budget,
        metadata=request.metadata,
    )
    validated = OrchestrationRunResponse(**result)
    if validated.status in ("waiting_human_input", "waiting_approval"):
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=validated.model_dump(mode="json"),
        )
    return validated


@router.get("/runs", response_model=list[OrchestrationRunResponse])
async def list_runs(
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[OrchestrationRunResponse]:
    """List orchestration runs owned by the authenticated user."""
    rows = await list_orchestration_runs(db, user=auth.user, limit=limit)
    return [OrchestrationRunResponse(**row) for row in rows]


@router.get("/runs/{thread_id}", response_model=OrchestrationRunResponse)
async def get_run(
    thread_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> OrchestrationRunResponse:
    """Retrieve the latest persisted state of an orchestration thread."""
    row = await get_orchestration_run(db, user=auth.user, thread_id=thread_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Orchestration thread not found",
        )
    return OrchestrationRunResponse(**row)


@router.get(
    "/runs/{thread_id}/checkpoints",
    response_model=list[OrchestrationCheckpointResponse],
)
async def get_checkpoints(
    thread_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[OrchestrationCheckpointResponse]:
    """List persisted checkpoints for debugging or inspecting workflow progression."""
    rows = await list_orchestration_checkpoints(db, user=auth.user, thread_id=thread_id, limit=limit)
    if rows is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Orchestration thread not found",
        )
    return [OrchestrationCheckpointResponse(**row) for row in rows]


@router.post("/runs/{thread_id}/resume", response_model=OrchestrationRunResponse)
async def resume_run(
    thread_id: str,
    request: OrchestrationResumeRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> OrchestrationRunResponse | JSONResponse:
    """Resume a paused clarification or approval interrupt from its latest checkpoint."""
    try:
        row = await resume_orchestration_run(
            db,
            user=auth.user,
            thread_id=thread_id,
            resume_payload=HumanResumePayload(**request.model_dump()),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Orchestration thread not found",
        )
    validated = OrchestrationRunResponse(**row)
    if validated.status in ("waiting_human_input", "waiting_approval"):
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=validated.model_dump(mode="json"),
        )
    return validated
