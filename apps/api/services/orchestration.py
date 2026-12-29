"""Nexus OS — Orchestration Service integrating CentralIntelligence with DB & EventBus."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.worker.graphs.state import NexusState
from apps.worker.orchestration.checkpointer import CheckpointRecord
from apps.worker.orchestration.context import ContextAssembler
from apps.worker.orchestration.hitl import HumanResumePayload
from apps.worker.orchestration.intelligence import CentralIntelligence

try:
    from database.models import (
        Agent,
        Approval,
        Conversation,
        Message,
        ModelRecord,
        OrchestrationCheckpoint,
        OrchestrationRun,
        PermissionPolicy,
        Project,
        ToolExecution,
        User,
    )
    from services import memory as memory_service
    from services.audit import record_audit_log
    from services.events import event_bus
    from services.tools import tool_service
except ImportError:  # pragma: no cover
    from apps.api.database.models import (
        Agent,
        Approval,
        Conversation,
        Message,
        ModelRecord,
        OrchestrationCheckpoint,
        OrchestrationRun,
        PermissionPolicy,
        Project,
        ToolExecution,
        User,
    )
    from apps.api.services import memory as memory_service
    from apps.api.services.audit import record_audit_log
    from apps.api.services.events import event_bus
    from apps.api.services.tools import tool_service


class SQLAlchemyCheckpointer:
    """PostgreSQL/SQLite-backed persistent CheckpointStore for LangGraph workflows."""

    def __init__(self, db: AsyncSession, *, owner_id: uuid.UUID | None = None) -> None:
        self.db = db
        self.owner_id = owner_id

    async def save_checkpoint(
        self,
        *,
        thread_id: str,
        node_name: str,
        step_number: int,
        state: NexusState,
        parent_checkpoint_id: str | None = None,
        interrupt_type: str | None = None,
        interrupt_payload: dict[str, Any] | None = None,
        status: str = "saved",
    ) -> CheckpointRecord:
        if parent_checkpoint_id is None:
            latest = await self.get_latest_checkpoint(thread_id)
            if latest is not None:
                parent_checkpoint_id = latest.checkpoint_id

        record = CheckpointRecord(
            thread_id=thread_id,
            parent_checkpoint_id=parent_checkpoint_id,
            node_name=node_name,
            step_number=step_number,
            state=state.to_graph_dict(),
            interrupt_type=interrupt_type,
            interrupt_payload=interrupt_payload,
            status=status,
        )
        row = OrchestrationCheckpoint(
            owner_id=self.owner_id,
            thread_id=record.thread_id,
            checkpoint_id=record.checkpoint_id,
            parent_checkpoint_id=record.parent_checkpoint_id,
            node_name=record.node_name,
            step_number=record.step_number,
            state_json=record.state,
            interrupt_type=record.interrupt_type,
            interrupt_payload=record.interrupt_payload,
            status=record.status,
            scope="orchestration",
        )
        self.db.add(row)
        await self.db.flush()
        return record

    async def get_latest_checkpoint(self, thread_id: str) -> CheckpointRecord | None:
        stmt = (
            select(OrchestrationCheckpoint)
            .where(OrchestrationCheckpoint.thread_id == thread_id)
            .order_by(
                OrchestrationCheckpoint.step_number.desc(),
                OrchestrationCheckpoint.created_at.desc(),
            )
            .limit(1)
        )
        row = (await self.db.execute(stmt)).scalar_one_or_none()
        if row is None:
            return None
        return CheckpointRecord(
            checkpoint_id=row.checkpoint_id,
            thread_id=row.thread_id,
            parent_checkpoint_id=row.parent_checkpoint_id,
            node_name=row.node_name,
            step_number=row.step_number,
            state=dict(row.state_json or {}),
            interrupt_type=row.interrupt_type,
            interrupt_payload=row.interrupt_payload,
            status=row.status,
            created_at=row.created_at,
        )

    async def list_checkpoints(
        self,
        thread_id: str,
        *,
        limit: int = 50,
    ) -> list[CheckpointRecord]:
        stmt = (
            select(OrchestrationCheckpoint)
            .where(OrchestrationCheckpoint.thread_id == thread_id)
            .order_by(
                OrchestrationCheckpoint.step_number.desc(),
                OrchestrationCheckpoint.created_at.desc(),
            )
            .limit(limit)
        )
        rows = (await self.db.execute(stmt)).scalars().all()
        return [
            CheckpointRecord(
                checkpoint_id=r.checkpoint_id,
                thread_id=r.thread_id,
                parent_checkpoint_id=r.parent_checkpoint_id,
                node_name=r.node_name,
                step_number=r.step_number,
                state=dict(r.state_json or {}),
                interrupt_type=r.interrupt_type,
                interrupt_payload=r.interrupt_payload,
                status=r.status,
                created_at=r.created_at,
            )
            for r in rows
        ]

    async def upsert_run(self, state: NexusState) -> None:
        stmt = select(OrchestrationRun).where(OrchestrationRun.thread_id == state.thread_id)
        existing = (await self.db.execute(stmt)).scalar_one_or_none()
        if existing is None:
            existing = OrchestrationRun(
                owner_id=self.owner_id,
                thread_id=state.thread_id,
                request_id=state.request_id,
                conversation_id=state.conversation_id,
                project_id=state.project_id,
                source=state.source,
                user_request=state.user_request,
                started_at=state.started_at,
            )
            self.db.add(existing)

        existing.intent = state.intent
        existing.workflow_type = state.workflow_type
        existing.active_node = state.active_node
        existing.current_agent = state.current_agent
        existing.delegation_reason = state.delegation_reason
        existing.state_json = state.to_graph_dict()
        existing.approval_required = state.approval_required
        existing.approval_status = state.approval_status
        existing.approval_id = state.approval_id
        existing.clarification_required = state.clarification_required
        existing.clarification_question = state.clarification_question
        existing.loop_iteration = state.loop_iteration
        existing.max_iterations = state.max_iterations
        existing.tokens_used = state.tokens_used
        existing.cost_usd = Decimal(str(round(state.cost_usd, 6)))
        existing.error_message = state.error
        existing.final_response = state.final_response
        existing.completed_at = state.completed_at
        existing.status = state.status
        await self.db.flush()


def _build_db_context_provider(db: AsyncSession, user: User):
    async def _provide(
        _user_request: str,
        conversation_id: str | None,
        project_id: str | None,
        _user_id: str | None,
    ) -> dict[str, Any]:
        conv_msgs: list[dict[str, Any]] = []
        if conversation_id:
            try:
                conv_uuid = uuid.UUID(conversation_id)
                conv = (
                    await db.execute(
                        select(Conversation).where(
                            Conversation.id == conv_uuid,
                            Conversation.owner_id == user.id,
                        )
                    )
                ).scalar_one_or_none()
                if conv is not None:
                    msgs = (
                        await db.execute(
                            select(Message)
                            .where(Message.conversation_id == conv.id)
                            .order_by(Message.created_at.desc())
                            .limit(8)
                        )
                    ).scalars().all()
                    conv_msgs = [
                        {"role": m.role, "content": m.content}
                        for m in reversed(msgs)
                    ]
            except ValueError:
                pass

        proj_dict: dict[str, Any] | None = None
        if project_id:
            try:
                proj_uuid = uuid.UUID(project_id)
                proj = (
                    await db.execute(
                        select(Project).where(
                            Project.id == proj_uuid,
                            Project.owner_id == user.id,
                        )
                    )
                ).scalar_one_or_none()
                if proj is not None:
                    proj_dict = {
                        "id": str(proj.id),
                        "name": proj.name,
                        "status": proj.status,
                    }
            except ValueError:
                proj_dict = {"id": project_id, "name": project_id}

        models = (
            await db.execute(
                select(ModelRecord).where(ModelRecord.enabled.is_(True)).limit(10)
            )
        ).scalars().all()
        agents = (
            await db.execute(select(Agent).where(Agent.is_enabled.is_(True)).limit(10))
        ).scalars().all()
        execs = (
            await db.execute(
                select(ToolExecution)
                .where(ToolExecution.owner_id == user.id)
                .order_by(ToolExecution.created_at.desc())
                .limit(5)
            )
        ).scalars().all()
        policies = (
            await db.execute(
                select(PermissionPolicy).where(PermissionPolicy.status == "active").limit(20)
            )
        ).scalars().all()

        curated_memories: list[dict[str, Any]] = []
        try:
            resolved_project_id = (
                str(proj_dict.get("id")) if proj_dict and proj_dict.get("id") else project_id
            )
            curated_memories = await memory_service.retrieve_memory_context(
                db,
                owner_id=str(user.id),
                query=_user_request,
                project_id=resolved_project_id,
                limit=5,
                record_access=False,
            )
        except Exception:  # pragma: no cover - memory retrieval must never break orchestration
            curated_memories = []

        return {
            "conversation": conv_msgs,
            "memories": curated_memories,
            "project": proj_dict,
            "recent_executions": [
                {
                    "tool_id": e.tool_id,
                    "action": e.action,
                    "status": e.status,
                    "agent_id": e.agent_id,
                }
                for e in execs
            ],
            "available_models": [
                {"model_id": m.model_id, "provider": m.provider, "status": m.health_status}
                for m in models
            ],
            "available_tools": [
                {"identifier": t.identifier, "permission": t.permission_requirements.value}
                for t in tool_service.registry.list_definitions()
            ],
            "permissions": {
                "user_role": user.role,
                "active_policy_count": len(policies),
                "available_agents": [a.slug for a in agents],
            },
        }

    return _provide


async def _ingest_orchestration_task_memories(
    db: AsyncSession, user: User, state: NexusState
) -> None:
    """Persist task outcomes (progress/errors) from an orchestration run as memories."""
    completed = [item for item in state.completed_tasks if isinstance(item, Mapping)]
    failed = [item for item in state.failed_tasks if isinstance(item, Mapping)]
    entries = [(True, item) for item in completed[-5:]] + [(False, item) for item in failed[-5:]]
    if not entries:
        return
    resolved_project_id: str | None = None
    if state.project_id:
        try:
            project = await memory_service.get_visible_project(
                db, owner_id=str(user.id), project_id=state.project_id
            )
            resolved_project_id = str(project.id) if project is not None else state.project_id
        except Exception:  # pragma: no cover
            resolved_project_id = state.project_id
    for succeeded, raw_task in entries:
        task_payload: dict[str, Any] = dict(raw_task)
        task_payload.setdefault("task_id", task_payload.get("id") or state.request_id)
        if not task_payload.get("title"):
            task_payload["title"] = (state.user_request or "")[:80]
        current_status = str(task_payload.get("status") or "").lower()
        if succeeded:
            if current_status not in {"completed", "done", "success"}:
                task_payload["status"] = "completed"
        else:
            if current_status not in {"failed", "blocked", "cancelled"}:
                task_payload["status"] = "failed"
            if not task_payload.get("error"):
                task_payload["error"] = state.error or "Orchestration task failed"
        try:
            await memory_service.extract_task_memories(
                db,
                owner_id=str(user.id),
                task=task_payload,
                project_id=resolved_project_id,
            )
        except Exception:  # pragma: no cover - memory extraction must never break orchestration
            continue


async def _emit_orchestration_event(
    event_type: str,
    state: NexusState,
    payload: dict[str, Any],
) -> None:
    await event_bus.emit(
        event_type,
        agent_id=state.current_agent,
        task_id=state.request_id,
        payload=payload,
    )


def _state_to_response(state: NexusState, *, engine: str = "langgraph") -> dict[str, Any]:
    return {
        "thread_id": state.thread_id,
        "request_id": state.request_id,
        "source": state.source,
        "user_request": state.user_request,
        "intent": state.intent,
        "workflow_type": state.workflow_type,
        "active_node": state.active_node,
        "current_agent": state.current_agent,
        "delegation_reason": state.delegation_reason,
        "assigned_agents": state.assigned_agents,
        "approval_required": state.approval_required,
        "approval_status": state.approval_status,
        "approval_id": state.approval_id,
        "clarification_required": state.clarification_required,
        "clarification_question": state.clarification_question,
        "pending_interrupt": state.pending_interrupt,
        "execution_plan": state.execution_plan,
        "completed_tasks": state.completed_tasks,
        "failed_tasks": state.failed_tasks,
        "tool_invocations": state.tool_invocations,
        "evaluation": state.evaluation,
        "node_history": state.node_history,
        "loop_iteration": state.loop_iteration,
        "max_iterations": state.max_iterations,
        "tokens_used": state.tokens_used,
        "cost_usd": state.cost_usd,
        "error": state.error,
        "status": state.status,
        "final_response": state.final_response,
        "engine": engine,
        "started_at": state.started_at,
        "completed_at": state.completed_at,
    }


def _build_intelligence(db: AsyncSession, user: User) -> CentralIntelligence:
    checkpointer = SQLAlchemyCheckpointer(db, owner_id=user.id)
    assembler = ContextAssembler(provider=_build_db_context_provider(db, user))

    async def _create_approval(state: NexusState, action: str, reason: str) -> str:
        row = Approval(
            owner_id=user.id,
            action=f"orchestration:{action}",
            resource=f"thread:{state.thread_id}",
            reason=reason,
            payload={
                "thread_id": state.thread_id,
                "user_request": state.user_request,
                "intent": state.intent,
            },
            decision="pending",
            status="pending",
            scope="orchestration",
        )
        db.add(row)
        await db.flush()
        return str(row.id)

    return CentralIntelligence(
        checkpointer=checkpointer,
        context_assembler=assembler,
        event_callback=_emit_orchestration_event,
        approval_creator=_create_approval,
    )


async def start_orchestration_run(
    db: AsyncSession,
    *,
    user: User,
    user_request: str,
    source: str = "chat",
    thread_id: str | None = None,
    conversation_id: str | None = None,
    project_id: str | None = None,
    max_iterations: int = 3,
    max_execution_seconds: int = 300,
    max_token_budget: int = 50000,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ci = _build_intelligence(db, user)
    state = await ci.process_request(
        user_request,
        source=source,
        thread_id=thread_id,
        conversation_id=conversation_id,
        project_id=project_id,
        user_id=str(user.id),
        max_iterations=max_iterations,
        max_execution_seconds=max_execution_seconds,
        max_token_budget=max_token_budget,
        metadata=metadata,
    )
    await _ingest_orchestration_task_memories(db, user, state)
    await record_audit_log(
        db,
        action="orchestration.run",
        resource=f"thread:{state.thread_id}",
        actor_id=str(user.id),
        user_id=user.id,
        decision="allow" if not state.approval_required else "require_approval",
        details={
            "intent": state.intent,
            "workflow_type": state.workflow_type,
            "status": state.status,
            "engine": ci.graph.engine_name,
        },
    )
    return _state_to_response(state, engine=ci.graph.engine_name)


async def resume_orchestration_run(
    db: AsyncSession,
    *,
    user: User,
    thread_id: str,
    resume_payload: HumanResumePayload,
) -> dict[str, Any] | None:
    run_row = (
        await db.execute(
            select(OrchestrationRun).where(
                OrchestrationRun.thread_id == thread_id,
                OrchestrationRun.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if run_row is None:
        return None

    ci = _build_intelligence(db, user)
    state = await ci.resume_thread(thread_id, resume_payload)
    await _ingest_orchestration_task_memories(db, user, state)
    if state.approval_id and state.approval_status in ("approved", "rejected"):
        try:
            approval_uuid = uuid.UUID(state.approval_id)
            approval_row = (
                await db.execute(
                    select(Approval).where(
                        Approval.id == approval_uuid,
                        Approval.owner_id == user.id,
                    )
                )
            ).scalar_one_or_none()
            if approval_row is not None and approval_row.status == "pending":
                approval_row.decision = state.approval_status
                approval_row.status = state.approval_status
                approval_row.decision_note = resume_payload.decision_note or None
                approval_row.decided_by_id = user.id
                approval_row.decided_at = datetime.now(UTC)
                await db.flush()
        except ValueError:
            pass
    await record_audit_log(
        db,
        action="orchestration.resume",
        resource=f"thread:{thread_id}",
        actor_id=str(user.id),
        user_id=user.id,
        decision="allow",
        details={"response_type": resume_payload.response_type, "status": state.status},
    )
    return _state_to_response(state, engine=ci.graph.engine_name)


async def list_orchestration_runs(
    db: AsyncSession,
    *,
    user: User,
    limit: int = 50,
) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(OrchestrationRun)
            .where(OrchestrationRun.owner_id == user.id)
            .order_by(OrchestrationRun.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    results: list[dict[str, Any]] = []
    for row in rows:
        if row.state_json:
            st = NexusState.from_graph_dict(row.state_json)
            results.append(_state_to_response(st))
    return results


async def get_orchestration_run(
    db: AsyncSession,
    *,
    user: User,
    thread_id: str,
) -> dict[str, Any] | None:
    row = (
        await db.execute(
            select(OrchestrationRun).where(
                OrchestrationRun.thread_id == thread_id,
                OrchestrationRun.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if row is None or not row.state_json:
        return None
    return _state_to_response(NexusState.from_graph_dict(row.state_json))


async def list_orchestration_checkpoints(
    db: AsyncSession,
    *,
    user: User,
    thread_id: str,
    limit: int = 50,
) -> list[dict[str, Any]] | None:
    run_row = (
        await db.execute(
            select(OrchestrationRun).where(
                OrchestrationRun.thread_id == thread_id,
                OrchestrationRun.owner_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if run_row is None:
        return None
    cp = SQLAlchemyCheckpointer(db, owner_id=user.id)
    records = await cp.list_checkpoints(thread_id, limit=limit)
    return [
        {
            "checkpoint_id": r.checkpoint_id,
            "thread_id": r.thread_id,
            "parent_checkpoint_id": r.parent_checkpoint_id,
            "node_name": r.node_name,
            "step_number": r.step_number,
            "interrupt_type": r.interrupt_type,
            "interrupt_payload": r.interrupt_payload,
            "status": r.status,
            "created_at": r.created_at,
        }
        for r in records
    ]
