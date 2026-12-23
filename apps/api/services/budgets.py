"""Nexus OS — Multi-scope Budget Manager & Model Usage Telemetry Service."""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from config import settings
    from database.models import Budget, ModelUsageLog, utc_now
    from services.audit import record_audit_log
    from services.events import event_bus
except ImportError:  # pragma: no cover
    from apps.api.config import settings
    from apps.api.database.models import Budget, ModelUsageLog, utc_now
    from apps.api.services.audit import record_audit_log
    from apps.api.services.events import event_bus


def serialize_budget(budget: Budget) -> dict[str, Any]:
    limit_val = float(budget.limit_usd)
    spent_val = float(budget.spent_usd)
    remaining = max(0.0, round(limit_val - spent_val, 6))
    utilization = round((spent_val / limit_val) * 100.0, 2) if limit_val > 0 else 0.0
    return {
        "id": str(budget.id),
        "scope_type": budget.scope_type,
        "scope_id": budget.scope_id,
        "limit_usd": limit_val,
        "spent_usd": spent_val,
        "remaining_usd": remaining,
        "utilization_percent": utilization,
        "period": budget.period,
        "hard_limit": budget.hard_limit,
        "period_start": budget.period_start,
        "status": budget.status,
        "created_at": budget.created_at,
        "updated_at": budget.updated_at,
    }


def serialize_usage_log(item: ModelUsageLog) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "model_id": item.model_id,
        "provider": item.provider,
        "request_id": item.request_id,
        "agent_id": item.agent_id,
        "project_id": item.project_id,
        "workflow_id": item.workflow_id,
        "task_id": item.task_id,
        "prompt_tokens": item.prompt_tokens,
        "completion_tokens": item.completion_tokens,
        "total_tokens": item.total_tokens,
        "cost_usd": float(item.cost_usd),
        "latency_ms": item.latency_ms,
        "fallback_used": item.fallback_used,
        "error_message": item.error_message,
        "status": item.status,
        "created_at": item.created_at,
    }


async def ensure_default_budgets(
    db: AsyncSession,
    owner_id: uuid.UUID | None = None,
) -> list[Budget]:
    """Ensure baseline global daily and per-request budgets exist."""
    existing = (await db.execute(select(Budget))).scalars().all()
    if existing:
        return list(existing)

    now = utc_now()
    defaults = [
        Budget(
            owner_id=owner_id,
            scope_type="global",
            scope_id="global",
            limit_usd=Decimal(str(settings.DEFAULT_GLOBAL_DAILY_BUDGET_USD)),
            spent_usd=Decimal(0),
            period="daily",
            hard_limit=True,
            period_start=now,
            status="active",
            scope="budget",
        ),
        Budget(
            owner_id=owner_id,
            scope_type="request",
            scope_id="default",
            limit_usd=Decimal(str(settings.DEFAULT_REQUEST_MAX_COST_USD)),
            spent_usd=Decimal(0),
            period="per_request",
            hard_limit=True,
            period_start=now,
            status="active",
            scope="budget",
        ),
    ]
    db.add_all(defaults)
    await db.flush()
    return defaults


def _refresh_period_if_needed(budget: Budget) -> None:
    now = utc_now()
    daily_expired = budget.period == "daily" and (now - budget.period_start) >= timedelta(days=1)
    monthly_expired = budget.period == "monthly" and (
        (now.year, now.month) != (budget.period_start.year, budget.period_start.month)
    )
    if daily_expired or monthly_expired:
        budget.spent_usd = Decimal(0)
        budget.period_start = now


def _budget_matches_context(
    budget: Budget,
    *,
    agent_id: str | None = None,
    project_id: str | None = None,
    workflow_id: str | None = None,
    request_id: str | None = None,
) -> bool:
    if budget.status != "active":
        return False
    if budget.scope_type == "global":
        return True
    if budget.scope_type == "request":
        return budget.scope_id in (None, "default", request_id)
    if budget.scope_type == "agent":
        return bool(agent_id) and budget.scope_id in (None, agent_id)
    if budget.scope_type == "project":
        return bool(project_id) and budget.scope_id in (None, project_id)
    if budget.scope_type == "workflow":
        return bool(workflow_id) and budget.scope_id in (None, workflow_id)
    return False


async def list_budgets(
    db: AsyncSession,
    *,
    scope_type: str | None = None,
) -> list[dict[str, Any]]:
    await ensure_default_budgets(db)
    stmt = select(Budget).order_by(Budget.scope_type.asc(), Budget.created_at.asc())
    if scope_type:
        stmt = stmt.where(Budget.scope_type == scope_type)
    rows = (await db.execute(stmt)).scalars().all()
    for row in rows:
        _refresh_period_if_needed(row)
    await db.flush()
    return [serialize_budget(row) for row in rows]


async def create_budget(
    db: AsyncSession,
    *,
    owner_id: uuid.UUID | None,
    scope_type: str,
    scope_id: str | None,
    limit_usd: float,
    period: str = "daily",
    hard_limit: bool = True,
) -> dict[str, Any]:
    normalized_scope_id = scope_id
    if scope_type == "global" and not normalized_scope_id:
        normalized_scope_id = "global"
    elif scope_type == "request" and not normalized_scope_id:
        normalized_scope_id = "default"

    # Upsert if a matching active budget for exact (scope_type, scope_id, period) exists
    stmt = select(Budget).where(
        Budget.scope_type == scope_type,
        Budget.scope_id == normalized_scope_id,
        Budget.period == period,
    )
    existing = (await db.execute(stmt)).scalar_one_or_none()
    if existing is not None:
        existing.limit_usd = Decimal(str(round(limit_usd, 6)))
        existing.hard_limit = hard_limit
        existing.status = "active"
        await db.flush()
        return serialize_budget(existing)

    budget = Budget(
        owner_id=owner_id,
        scope_type=scope_type,
        scope_id=normalized_scope_id,
        limit_usd=Decimal(str(round(limit_usd, 6))),
        spent_usd=Decimal(0),
        period=period,
        hard_limit=hard_limit,
        period_start=utc_now(),
        status="active",
        scope="budget",
    )
    db.add(budget)
    await db.flush()
    await record_audit_log(
        db,
        action="budget.create",
        resource=f"budget:{budget.id}",
        actor_id=str(owner_id) if owner_id else "system",
        user_id=owner_id,
        details={"scope_type": scope_type, "scope_id": normalized_scope_id, "limit_usd": limit_usd},
    )
    return serialize_budget(budget)


async def update_budget(
    db: AsyncSession,
    *,
    budget_id: uuid.UUID,
    owner_id: uuid.UUID | None,
    limit_usd: float | None = None,
    spent_usd: float | None = None,
    period: str | None = None,
    hard_limit: bool | None = None,
    status: str | None = None,
) -> dict[str, Any] | None:
    budget = (await db.execute(select(Budget).where(Budget.id == budget_id))).scalar_one_or_none()
    if budget is None:
        return None
    if limit_usd is not None:
        budget.limit_usd = Decimal(str(round(limit_usd, 6)))
    if spent_usd is not None:
        budget.spent_usd = Decimal(str(round(spent_usd, 6)))
    if period is not None:
        budget.period = period
    if hard_limit is not None:
        budget.hard_limit = hard_limit
    if status is not None:
        budget.status = status
    await db.flush()
    await record_audit_log(
        db,
        action="budget.update",
        resource=f"budget:{budget.id}",
        actor_id=str(owner_id) if owner_id else "system",
        user_id=owner_id,
        details={"limit_usd": float(budget.limit_usd), "status": budget.status},
    )
    return serialize_budget(budget)


async def check_budget(
    db: AsyncSession,
    *,
    estimated_cost_usd: float = 0.0,
    agent_id: str | None = None,
    project_id: str | None = None,
    workflow_id: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Check whether an estimated spend fits inside all matching active budgets."""
    budgets = (await db.execute(select(Budget).where(Budget.status == "active"))).scalars().all()
    if not budgets:
        budgets = await ensure_default_budgets(db)

    remaining_by_scope: dict[str, float] = {}
    for budget in budgets:
        _refresh_period_if_needed(budget)
        if not _budget_matches_context(
            budget,
            agent_id=agent_id,
            project_id=project_id,
            workflow_id=workflow_id,
            request_id=request_id,
        ):
            continue

        limit_val = float(budget.limit_usd)
        spent_val = 0.0 if budget.period == "per_request" and budget.scope_id in (None, "default") else float(budget.spent_usd)
        remaining = max(0.0, round(limit_val - spent_val, 6))
        scope_key = f"{budget.scope_type}:{budget.scope_id or 'default'}"
        remaining_by_scope[scope_key] = remaining

        is_exhausted = budget.period != "per_request" and spent_val >= limit_val
        if budget.hard_limit and (is_exhausted or (spent_val + estimated_cost_usd) > limit_val):
            return {
                "allowed": False,
                "reason": (
                    f"Estimated cost ${estimated_cost_usd:.6f} exceeds {budget.scope_type} "
                    f"budget ({scope_key}) remaining ${remaining:.6f} / ${limit_val:.6f}"
                ),
                "blocked_scope": budget.scope_type,
                "estimated_cost_usd": estimated_cost_usd,
                "remaining_by_scope": remaining_by_scope,
            }

    return {
        "allowed": True,
        "reason": "Within configured budgets",
        "blocked_scope": None,
        "estimated_cost_usd": estimated_cost_usd,
        "remaining_by_scope": remaining_by_scope,
    }


async def record_usage(
    db: AsyncSession,
    *,
    owner_id: uuid.UUID | None,
    model_id: str,
    provider: str = "litellm",
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    cost_usd: float = 0.0,
    latency_ms: float | None = None,
    fallback_used: bool = False,
    error_message: str | None = None,
    status: str = "success",
    request_id: str | None = None,
    agent_id: str | None = None,
    project_id: str | None = None,
    workflow_id: str | None = None,
    task_id: str | None = None,
) -> ModelUsageLog:
    """Persist a ModelUsageLog row and increment matching active budgets."""
    total_tokens = prompt_tokens + completion_tokens
    log_row = ModelUsageLog(
        owner_id=owner_id,
        model_id=model_id,
        provider=provider,
        request_id=request_id,
        agent_id=agent_id,
        project_id=project_id,
        workflow_id=workflow_id,
        task_id=task_id,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        cost_usd=Decimal(str(round(cost_usd, 6))),
        latency_ms=latency_ms,
        fallback_used=fallback_used,
        error_message=error_message,
        status=status,
        scope="telemetry",
    )
    db.add(log_row)

    if cost_usd > 0:
        budgets = (await db.execute(select(Budget).where(Budget.status == "active"))).scalars().all()
        delta = Decimal(str(round(cost_usd, 6)))
        for budget in budgets:
            _refresh_period_if_needed(budget)
            # Only accumulate persistent periods (daily/monthly/total) or specific request_id budgets
            if budget.period == "per_request" and budget.scope_id in (None, "default"):
                continue
            if not _budget_matches_context(
                budget,
                agent_id=agent_id,
                project_id=project_id,
                workflow_id=workflow_id,
                request_id=request_id,
            ):
                continue

            prev_spent = float(budget.spent_usd)
            budget.spent_usd = budget.spent_usd + delta
            new_spent = float(budget.spent_usd)
            limit_val = float(budget.limit_usd)
            if limit_val > 0:
                prev_pct = (prev_spent / limit_val) * 100.0
                new_pct = (new_spent / limit_val) * 100.0
                if (prev_pct < 80.0 <= new_pct) or (prev_pct < 100.0 <= new_pct):
                    await event_bus.emit(
                        "budget.threshold_reached",
                        task_id=task_id,
                        agent_id=agent_id,
                        payload={
                            "budget_id": str(budget.id),
                            "scope_type": budget.scope_type,
                            "scope_id": budget.scope_id,
                            "spent_usd": new_spent,
                            "limit_usd": limit_val,
                            "utilization_percent": round(new_pct, 2),
                        },
                    )

    await db.flush()
    return log_row


async def get_usage_summary(
    db: AsyncSession,
    *,
    limit: int = 50,
    model_id: str | None = None,
) -> dict[str, Any]:
    """Return aggregated model usage metrics and recent usage logs."""
    agg_stmt = select(
        ModelUsageLog.model_id,
        ModelUsageLog.provider,
        func.count(ModelUsageLog.id),
        func.coalesce(func.sum(ModelUsageLog.total_tokens), 0),
        func.coalesce(func.sum(ModelUsageLog.cost_usd), 0),
        func.avg(ModelUsageLog.latency_ms),
    ).group_by(ModelUsageLog.model_id, ModelUsageLog.provider)
    if model_id:
        agg_stmt = agg_stmt.where(ModelUsageLog.model_id == model_id)

    agg_rows = (await db.execute(agg_stmt)).all()
    by_model = []
    total_requests = 0
    total_tokens = 0
    total_cost = 0.0
    for m_id, provider, reqs, tokens, cost, avg_lat in agg_rows:
        reqs_int = int(reqs or 0)
        tokens_int = int(tokens or 0)
        cost_flt = float(cost or 0.0)
        total_requests += reqs_int
        total_tokens += tokens_int
        total_cost += cost_flt
        by_model.append(
            {
                "model_id": m_id,
                "provider": provider,
                "requests": reqs_int,
                "total_tokens": tokens_int,
                "cost_usd": round(cost_flt, 6),
                "avg_latency_ms": round(float(avg_lat), 2) if avg_lat is not None else None,
            }
        )

    logs_stmt = select(ModelUsageLog).order_by(ModelUsageLog.created_at.desc()).limit(limit)
    if model_id:
        logs_stmt = logs_stmt.where(ModelUsageLog.model_id == model_id)
    log_rows = (await db.execute(logs_stmt)).scalars().all()

    return {
        "total_requests": total_requests,
        "total_tokens": total_tokens,
        "total_cost_usd": round(total_cost, 6),
        "by_model": by_model,
        "logs": [serialize_usage_log(r) for r in log_rows],
    }
