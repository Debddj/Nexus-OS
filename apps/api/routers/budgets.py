"""Nexus OS — Multi-Scope Budgets Router."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from auth.dependencies import AuthContext, get_current_auth
    from database import get_db
    from schemas.budgets import (
        BudgetCheckRequest,
        BudgetCheckResponse,
        BudgetCreate,
        BudgetResponse,
        BudgetUpdate,
    )
    from services.budgets import (
        check_budget,
        create_budget,
        list_budgets,
        update_budget,
    )
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, get_current_auth
    from apps.api.database import get_db
    from apps.api.schemas.budgets import (
        BudgetCheckRequest,
        BudgetCheckResponse,
        BudgetCreate,
        BudgetResponse,
        BudgetUpdate,
    )
    from apps.api.services.budgets import (
        check_budget,
        create_budget,
        list_budgets,
        update_budget,
    )

router = APIRouter()


@router.get("", response_model=list[BudgetResponse])
@router.get("/", response_model=list[BudgetResponse], include_in_schema=False)
async def get_budgets(
    scope_type: str | None = Query(default=None),
    _auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[BudgetResponse]:
    items = await list_budgets(db, scope_type=scope_type)
    return [BudgetResponse(**item) for item in items]


@router.post("", response_model=BudgetResponse, status_code=status.HTTP_201_CREATED)
@router.post("/", response_model=BudgetResponse, status_code=status.HTTP_201_CREATED, include_in_schema=False)
async def post_budget(
    payload: BudgetCreate,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> BudgetResponse:
    created = await create_budget(
        db,
        owner_id=auth.user.id,
        scope_type=payload.scope_type,
        scope_id=payload.scope_id,
        limit_usd=payload.limit_usd,
        period=payload.period,
        hard_limit=payload.hard_limit,
    )
    return BudgetResponse(**created)


@router.put("/{budget_id}", response_model=BudgetResponse)
@router.patch("/{budget_id}", response_model=BudgetResponse, include_in_schema=False)
async def put_budget(
    budget_id: str,
    payload: BudgetUpdate,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> BudgetResponse:
    try:
        budget_uuid = uuid.UUID(budget_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Budget not found") from exc

    updated = await update_budget(
        db,
        budget_id=budget_uuid,
        owner_id=auth.user.id,
        **payload.model_dump(exclude_unset=True),
    )
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Budget not found")
    return BudgetResponse(**updated)


@router.post("/check", response_model=BudgetCheckResponse)
async def check_budget_endpoint(
    payload: BudgetCheckRequest,
    _auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> BudgetCheckResponse:
    res = await check_budget(
        db,
        estimated_cost_usd=payload.estimated_cost_usd,
        agent_id=payload.agent_id,
        project_id=payload.project_id,
        workflow_id=payload.workflow_id,
        request_id=payload.request_id,
    )
    return BudgetCheckResponse(**res)
