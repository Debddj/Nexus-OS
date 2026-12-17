"""Nexus OS — Database-backed agents and execution service."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from database.models import Agent, AgentRun, Execution, User, utc_now
    from services.audit import record_audit_log
    from services.events import event_bus
    from services.seed import ensure_default_agents
except ImportError:  # pragma: no cover
    from apps.api.database.models import Agent, AgentRun, Execution, User, utc_now
    from apps.api.services.audit import record_audit_log
    from apps.api.services.events import event_bus
    from apps.api.services.seed import ensure_default_agents


def serialize_agent(agent: Agent, execution_count: int = 0) -> dict[str, Any]:
    return {
        "id": str(agent.id),
        "slug": agent.slug,
        "name": agent.name,
        "role": agent.role,
        "description": agent.description,
        "status": agent.status,
        "default_model_id": agent.default_model_id,
        "execution_count": execution_count,
        "is_enabled": agent.is_enabled,
        "created_at": agent.created_at,
        "updated_at": agent.updated_at,
    }


async def resolve_agent(db: AsyncSession, agent_ref: str) -> Agent | None:
    """Lookup an agent by UUID or slug."""
    await ensure_default_agents(db)
    try:
        agent_uuid = uuid.UUID(agent_ref)
        stmt = select(Agent).where(Agent.id == agent_uuid)
    except ValueError:
        stmt = select(Agent).where(Agent.slug == agent_ref)
    return (await db.execute(stmt)).scalar_one_or_none()


async def list_agents_with_counts(db: AsyncSession) -> list[dict[str, Any]]:
    await ensure_default_agents(db)
    count_subq = (
        select(AgentRun.agent_id, func.count(AgentRun.id).label("run_count"))
        .group_by(AgentRun.agent_id)
        .subquery()
    )
    stmt = (
        select(Agent, func.coalesce(count_subq.c.run_count, 0))
        .outerjoin(count_subq, Agent.id == count_subq.c.agent_id)
        .order_by(Agent.created_at.asc())
    )
    rows = (await db.execute(stmt)).all()
    return [serialize_agent(agent, int(cnt)) for agent, cnt in rows]


async def execute_agent_run(
    db: AsyncSession,
    *,
    user: User,
    agent_ref: str,
    task_id: str | None = None,
    prompt: str | None = None,
    input_payload: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    agent = await resolve_agent(db, agent_ref)
    if agent is None:
        return None

    parsed_task_id: uuid.UUID | None = None
    if task_id:
        try:
            parsed_task_id = uuid.UUID(task_id)
        except ValueError:
            parsed_task_id = None

    now = utc_now()
    execution = Execution(
        owner_id=user.id,
        task_id=parsed_task_id,
        execution_type="agent",
        input_payload=input_payload or ({"prompt": prompt} if prompt else {}),
        started_at=now,
        status="queued",
        scope="workspace",
    )
    db.add(execution)
    await db.flush()

    run = AgentRun(
        owner_id=user.id,
        agent_id=agent.id,
        execution_id=execution.id,
        task_id=parsed_task_id,
        model_id=agent.default_model_id,
        input_contract=input_payload or ({"prompt": prompt} if prompt else {}),
        started_at=now,
        status="running",
        scope="execution",
    )
    db.add(run)
    agent.status = "running"
    await db.flush()

    await record_audit_log(
        db,
        action="agent.execute",
        resource=f"agent:{agent.slug}",
        actor_id=str(user.id),
        user_id=user.id,
        details={"execution_id": str(execution.id), "run_id": str(run.id)},
    )
    await event_bus.emit(
        "agent.started",
        task_id=str(parsed_task_id) if parsed_task_id else None,
        agent_id=agent.slug,
        payload={
            "agent_uuid": str(agent.id),
            "execution_id": str(execution.id),
            "run_id": str(run.id),
            "status": run.status,
            "description": f"Started {agent.name}",
        },
    )

    return {
        "id": str(run.id),
        "agent_id": agent.slug,
        "execution_id": str(execution.id),
        "task_id": str(parsed_task_id) if parsed_task_id else None,
        "status": run.status,
        "tokens_used": run.tokens_used,
        "cost_usd": float(run.cost_usd),
        "created_at": run.created_at,
        "completed_at": run.completed_at,
    }


async def list_agent_executions(db: AsyncSession, agent_ref: str) -> list[dict[str, Any]] | None:
    agent = await resolve_agent(db, agent_ref)
    if agent is None:
        return None
    stmt = (
        select(AgentRun)
        .where(AgentRun.agent_id == agent.id)
        .order_by(AgentRun.created_at.desc())
    )
    runs = (await db.execute(stmt)).scalars().all()
    return [
        {
            "id": str(r.id),
            "agent_id": agent.slug,
            "task_id": str(r.task_id) if r.task_id else None,
            "status": r.status,
            "tokens_used": r.tokens_used,
            "cost_usd": float(r.cost_usd),
            "summary": (r.output_contract or {}).get("summary") if isinstance(r.output_contract, dict) else None,
            "created_at": r.created_at,
            "completed_at": r.completed_at,
        }
        for r in runs
    ]
