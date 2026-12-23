"""Nexus OS — Models Router (Discovery, Live Health, Routing, Usage & Benchmarks)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from packages.model_registry import (
    BudgetExceededError,
    NoAvailableModelError,
    RoutingConstraints,
)

try:
    from auth.dependencies import AuthContext, get_current_auth
    from database import get_db
    from schemas.budgets import ModelUsageSummary
    from schemas.domain import ModelTestResponse
    from schemas.models import (
        BenchmarkRecordResponse,
        BenchmarkRunRequest,
        BenchmarkRunResponse,
        ModelDetailResponse,
        ModelDiscoverResponse,
        ModelRouteRequest,
        ModelRouteResponse,
    )
    from services.budgets import get_usage_summary
    from services.models import model_service
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, get_current_auth
    from apps.api.database import get_db
    from apps.api.schemas.budgets import ModelUsageSummary
    from apps.api.schemas.domain import ModelTestResponse
    from apps.api.schemas.models import (
        BenchmarkRecordResponse,
        BenchmarkRunRequest,
        BenchmarkRunResponse,
        ModelDetailResponse,
        ModelDiscoverResponse,
        ModelRouteRequest,
        ModelRouteResponse,
    )
    from apps.api.services.budgets import get_usage_summary
    from apps.api.services.models import model_service

router = APIRouter()


@router.get("", response_model=list[ModelDetailResponse])
@router.get("/", response_model=list[ModelDetailResponse], include_in_schema=False)
async def list_models(
    _auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[ModelDetailResponse]:
    """List all registered models with verified capabilities and live health state."""
    items = await model_service.list_models(db)
    return [ModelDetailResponse(**item) for item in items]


@router.post("/discover", response_model=ModelDiscoverResponse)
async def discover_models(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> ModelDiscoverResponse:
    """Discover models from LiteLLM config.yaml, proxy /model/info, and Ollama /api/tags."""
    items = await model_service.sync_discovered_models(
        db,
        include_remote=True,
        owner_id=auth.user.id,
    )
    return ModelDiscoverResponse(
        discovered_count=len(items),
        models=[ModelDetailResponse(**item) for item in items],
    )


@router.post("/health-check", response_model=list[ModelDetailResponse])
async def run_all_health_checks(
    _auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[ModelDetailResponse]:
    """Run live provider health checks across all enabled models."""
    items = await model_service.check_all_models_health(db)
    return [ModelDetailResponse(**item) for item in items]


@router.post("/route", response_model=ModelRouteResponse)
async def route_model(
    payload: ModelRouteRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> ModelRouteResponse:
    """Preview intelligent routing selection and fallback chain for a prompt."""
    constraints = RoutingConstraints(
        required_capabilities=payload.required_capabilities,
        min_context_window=payload.min_context_window,
        max_cost_usd=payload.max_cost_usd,
        preferred_model_id=payload.preferred_model_id,
        require_streaming=payload.require_streaming,
        require_vision=payload.require_vision,
        require_structured_output=payload.require_structured_output,
        budget_context={
            "owner_id": str(auth.user.id),
            "agent_id": payload.agent_id,
            "project_id": payload.project_id,
            "workflow_id": payload.workflow_id,
        },
    )
    try:
        decision = await model_service.route_prompt(
            db,
            prompt=payload.prompt,
            constraints=constraints,
        )
    except BudgetExceededError as exc:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=str(exc)) from exc
    except NoAvailableModelError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

    return ModelRouteResponse(
        selected_model=decision.selected_model,
        fallback_chain=decision.fallback_chain,
        task_type=decision.task_type,
        reason=decision.reason,
        estimated_cost_usd=decision.estimated_cost_usd,
        budget_allowed=decision.budget_allowed,
    )


@router.get("/usage", response_model=ModelUsageSummary)
async def get_models_usage(
    limit: int = Query(default=50, ge=1, le=500),
    model_id: str | None = Query(default=None),
    _auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> ModelUsageSummary:
    """Return aggregated model usage, costs, and recent telemetry logs."""
    summary = await get_usage_summary(db, limit=limit, model_id=model_id)
    return ModelUsageSummary(**summary)


@router.get("/benchmarks", response_model=list[BenchmarkRecordResponse])
async def list_model_benchmarks(
    model_id: str | None = Query(default=None),
    category: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    _auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[BenchmarkRecordResponse]:
    """List persisted model benchmark results."""
    items = await model_service.list_benchmarks(
        db,
        model_id=model_id,
        category=category,
        limit=limit,
    )
    return [BenchmarkRecordResponse(**item) for item in items]


@router.post("/benchmarks/run", response_model=BenchmarkRunResponse)
async def run_model_benchmarks(
    payload: BenchmarkRunRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> BenchmarkRunResponse:
    """Execute the Phase 2 benchmark suite against a registered model and persist results."""
    try:
        result = await model_service.run_benchmarks(
            db,
            model_id=payload.model_id,
            owner_id=auth.user.id,
            suite_name=payload.suite_name,
            categories=payload.categories,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not found")
    return BenchmarkRunResponse(**result)


@router.get("/{model_id}/status", response_model=ModelDetailResponse)
async def get_model_status(
    model_id: str,
    _auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> ModelDetailResponse:
    """Get a model's registered metadata and health state."""
    item = await model_service.get_model(db, model_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not found")
    return ModelDetailResponse(**item)


@router.post("/{model_id}/test", response_model=ModelTestResponse)
async def test_model(
    model_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> ModelTestResponse:
    """Run a live health check probe against the model's provider adapter."""
    item = await model_service.check_model_health(db, model_id, owner_id=auth.user.id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not found")
    return ModelTestResponse(
        model_id=item["model_id"],
        status=item["health_status"],
        health_status=item["health_status"],
        latency_ms=item["avg_latency_ms"],
        error_count=item["error_count"],
        last_error=item["last_error"],
    )
