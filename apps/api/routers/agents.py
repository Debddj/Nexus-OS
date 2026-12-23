"""Nexus OS — Agents Router (DB-backed)."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from auth.dependencies import AuthContext, get_current_auth
    from database import get_db
    from database.models import AgentRun
    from schemas.agents import AgentExecuteRequest, AgentResponse, ExecutionResponse
    from services.agents import (
        execute_agent_run,
        list_agent_executions,
        list_agents_with_counts,
        resolve_agent,
        serialize_agent,
    )
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, get_current_auth
    from apps.api.database import get_db
    from apps.api.database.models import AgentRun
    from apps.api.schemas.agents import AgentExecuteRequest, AgentResponse, ExecutionResponse
    from apps.api.services.agents import (
        execute_agent_run,
        list_agent_executions,
        list_agents_with_counts,
        resolve_agent,
        serialize_agent,
    )

router = APIRouter()


@router.get("", response_model=list[AgentResponse])
@router.get("/", response_model=list[AgentResponse], include_in_schema=False)
async def list_agents(
    _auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[AgentResponse]:
    items = await list_agents_with_counts(db)
    return [AgentResponse(**item) for item in items]


@router.get("/{agent_id}", response_model=AgentResponse)
async def get_agent(
    agent_id: str,
    _auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> AgentResponse:
    agent = await resolve_agent(db, agent_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")
    cnt = (
        await db.execute(select(func.count(AgentRun.id)).where(AgentRun.agent_id == agent.id))
    ).scalar_one()
    return AgentResponse(**serialize_agent(agent, int(cnt)))


@router.post("/{agent_id}/execute", response_model=ExecutionResponse)
async def execute_agent(
    agent_id: str,
    payload: AgentExecuteRequest | None = Body(default=None),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> ExecutionResponse:
    req = payload or AgentExecuteRequest()
    result = await execute_agent_run(
        db,
        user=auth.user,
        agent_ref=agent_id,
        task_id=req.task_id,
        prompt=req.prompt,
        input_payload=req.input_payload,
    )
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")
    return ExecutionResponse(**result)


@router.get("/{agent_id}/executions", response_model=list[ExecutionResponse])
async def get_executions(
    agent_id: str,
    _auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[ExecutionResponse]:
    items = await list_agent_executions(db, agent_id)
    if items is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")
    return [ExecutionResponse(**item) for item in items]
