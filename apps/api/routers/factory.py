"""Nexus OS — Phase 5 Software Factory & Agent Registry Router."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from auth.dependencies import AuthContext, get_current_auth
    from database import get_db
    from schemas.factory import (
        AgentRegistryEntryResponse,
        FactoryRunCreateRequest,
        FactoryRunResponse,
    )
    from services.factory import (
        approve_prd_and_continue,
        get_factory_registry,
        get_factory_run,
        list_factory_runs,
        start_factory_run,
    )
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, get_current_auth
    from apps.api.database import get_db
    from apps.api.schemas.factory import (
        AgentRegistryEntryResponse,
        FactoryRunCreateRequest,
        FactoryRunResponse,
    )
    from apps.api.services.factory import (
        approve_prd_and_continue,
        get_factory_registry,
        get_factory_run,
        list_factory_runs,
        start_factory_run,
    )

router = APIRouter()


@router.get("/registry", response_model=list[AgentRegistryEntryResponse])
async def list_registry_agents(
    category: str | None = Query(default=None),
    _auth: AuthContext = Depends(get_current_auth),
) -> list[AgentRegistryEntryResponse]:
    """List dynamically registered management, development, and QA specialist agents."""
    reg = get_factory_registry()
    items = reg.list_by_category(category) if category else reg.list_all()
    return [AgentRegistryEntryResponse(**a.model_dump(mode="json")) for a in items]


@router.get("/registry/{agent_id}", response_model=AgentRegistryEntryResponse)
async def get_registry_agent(
    agent_id: str,
    _auth: AuthContext = Depends(get_current_auth),
) -> AgentRegistryEntryResponse:
    agent = get_factory_registry().get(agent_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Registry agent not found")
    return AgentRegistryEntryResponse(**agent.model_dump(mode="json"))


@router.post("/runs", response_model=FactoryRunResponse)
async def create_factory_run(
    request: FactoryRunCreateRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> FactoryRunResponse | JSONResponse:
    """Launch a complete multi-agent software development factory run."""
    data = await start_factory_run(
        db,
        user=auth.user,
        project_name=request.project_name,
        request=request.request,
        pause_for_prd_review=request.pause_for_prd_review,
        max_repairs=request.max_repairs,
    )
    validated = FactoryRunResponse(**data)
    if validated.status == "awaiting_prd_review":
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=validated.model_dump(mode="json"),
        )
    return validated


@router.get("/runs", response_model=list[FactoryRunResponse])
async def list_runs(
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[FactoryRunResponse]:
    rows = await list_factory_runs(db, user=auth.user, limit=limit)
    return [FactoryRunResponse(**r) for r in rows]


@router.get("/runs/{run_id}", response_model=FactoryRunResponse)
async def get_run(
    run_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> FactoryRunResponse:
    row = await get_factory_run(db, user=auth.user, run_id=run_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Factory run not found")
    return FactoryRunResponse(**row)


@router.post("/runs/{run_id}/approve-prd", response_model=FactoryRunResponse)
async def approve_prd(
    run_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> FactoryRunResponse:
    """Approve a generated PRD and continue into architecture, development, QA, and delivery."""
    try:
        row = await approve_prd_and_continue(db, user=auth.user, run_id=run_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Factory run not found")
    return FactoryRunResponse(**row)
