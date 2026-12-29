"""Nexus OS — Dashboards Router (DB-backed telemetry & system summary)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from auth.dependencies import AuthContext, get_current_auth
    from database import get_db
    from database.models import (
        Agent,
        AgentRun,
        Approval,
        Artifact,
        Conversation,
        Memory,
        Message,
        ModelUsageLog,
        Project,
        Task,
    )
    from schemas.domain import MetricsSummaryResponse, UsageMetricsResponse
    from services.seed import ensure_default_agents
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, get_current_auth
    from apps.api.database import get_db
    from apps.api.database.models import (
        Agent,
        AgentRun,
        Approval,
        Artifact,
        Conversation,
        Memory,
        Message,
        ModelUsageLog,
        Project,
        Task,
    )
    from apps.api.schemas.domain import MetricsSummaryResponse, UsageMetricsResponse
    from apps.api.services.seed import ensure_default_agents

router = APIRouter()


@router.get("/metrics/summary", response_model=MetricsSummaryResponse)
async def get_metrics_summary(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> MetricsSummaryResponse:
    """Aggregate live operational metrics from the database."""
    await ensure_default_agents(db)

    active_agents = (
        await db.execute(select(func.count(Agent.id)).where(Agent.status == "running"))
    ).scalar_one()
    total_agents = (await db.execute(select(func.count(Agent.id)))).scalar_one()
    total_projects = (
        await db.execute(
            select(func.count(Project.id)).where(
                (Project.owner_id == auth.user.id) | (Project.owner_id.is_(None))
            )
        )
    ).scalar_one()
    total_tasks = (
        await db.execute(
            select(func.count(Task.id)).where(
                (Task.owner_id == auth.user.id) | (Task.owner_id.is_(None))
            )
        )
    ).scalar_one()
    total_conversations = (
        await db.execute(
            select(func.count(Conversation.id)).where(Conversation.owner_id == auth.user.id)
        )
    ).scalar_one()
    pending_approvals = (
        await db.execute(select(func.count(Approval.id)).where(Approval.status == "pending"))
    ).scalar_one()
    memory_count = (
        await db.execute(
            select(func.count(Memory.id)).where(
                (Memory.owner_id == auth.user.id) | (Memory.owner_id.is_(None))
            )
        )
    ).scalar_one()
    legacy_memory_count = (
        await db.execute(
            select(func.count(Artifact.id)).where(Artifact.artifact_type == "memory")
        )
    ).scalar_one()
    memory_count = int(memory_count) + int(legacy_memory_count)

    runs_agg = (
        await db.execute(
            select(
                func.coalesce(func.sum(AgentRun.tokens_used), 0),
                func.coalesce(func.sum(AgentRun.cost_usd), 0),
                func.count(AgentRun.id),
            )
        )
    ).one()
    usage_agg = (
        await db.execute(
            select(
                func.coalesce(func.sum(ModelUsageLog.total_tokens), 0),
                func.coalesce(func.sum(ModelUsageLog.cost_usd), 0),
                func.count(ModelUsageLog.id),
                func.avg(ModelUsageLog.latency_ms),
            )
        )
    ).one()
    msg_count = (await db.execute(select(func.count(Message.id)))).scalar_one()
    msg_latency = (
        await db.execute(select(func.coalesce(func.avg(Message.latency_ms), 0)))
    ).scalar_one()

    total_tokens = int(runs_agg[0] or 0) + int(usage_agg[0] or 0)
    total_cost = float(runs_agg[1] or 0.0) + float(usage_agg[1] or 0.0)
    total_requests = int(runs_agg[2] or 0) + int(usage_agg[2] or 0) + int(msg_count or 0)
    avg_lat = round(float(usage_agg[3])) if usage_agg[3] is not None else int(msg_latency or 0)

    return MetricsSummaryResponse(
        cpu_percent=0.0,
        memory_percent=0.0,
        gpu_percent=None,
        active_agents=int(active_agents),
        total_agents=int(total_agents),
        total_projects=int(total_projects),
        total_tasks=int(total_tasks),
        total_conversations=int(total_conversations),
        pending_approvals=int(pending_approvals),
        total_tokens_today=total_tokens,
        total_cost_today=round(total_cost, 6),
        requests_today=total_requests,
        avg_latency_ms=avg_lat,
        memory_count=int(memory_count),
    )


@router.get("/metrics/usage", response_model=UsageMetricsResponse)
async def get_usage_metrics(
    _auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> UsageMetricsResponse:
    """Return per-model usage breakdown from ModelUsageLog (and AgentRun fallback)."""
    rows = (
        await db.execute(
            select(
                ModelUsageLog.model_id,
                func.count(ModelUsageLog.id),
                func.coalesce(func.sum(ModelUsageLog.total_tokens), 0),
                func.coalesce(func.sum(ModelUsageLog.cost_usd), 0),
            ).group_by(ModelUsageLog.model_id)
        )
    ).all()
    if rows:
        data = [
            {
                "model_id": model_id or "unknown",
                "runs": int(runs),
                "tokens_used": int(tokens or 0),
                "cost_usd": float(cost or 0.0),
            }
            for model_id, runs, tokens, cost in rows
        ]
        return UsageMetricsResponse(data=data)

    run_rows = (
        await db.execute(
            select(
                AgentRun.model_id,
                func.count(AgentRun.id),
                func.coalesce(func.sum(AgentRun.tokens_used), 0),
                func.coalesce(func.sum(AgentRun.cost_usd), 0),
            ).group_by(AgentRun.model_id)
        )
    ).all()
    data = [
        {
            "model_id": model_id or "unknown",
            "runs": int(runs),
            "tokens_used": int(tokens or 0),
            "cost_usd": float(cost or 0.0),
        }
        for model_id, runs, tokens, cost in run_rows
    ]
    return UsageMetricsResponse(data=data)
