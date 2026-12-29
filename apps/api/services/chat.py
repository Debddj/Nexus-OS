"""Nexus OS — Database-backed chat & conversation service routed via ModelRouter + Gateway."""

from __future__ import annotations

import uuid
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from packages.model_registry import (
    BudgetExceededError,
    NoAvailableModelError,
    RoutingConstraints,
)
from packages.provider_adapters import ChatMessage, ModelRequest, ProviderUnavailableError

try:
    from database.models import Agent, Conversation, Message, Project, User, utc_now
    from services import memory as memory_service
    from services.audit import record_audit_log
    from services.budgets import record_usage
    from services.events import event_bus
    from services.models import model_service
except ImportError:  # pragma: no cover
    from apps.api.database.models import Agent, Conversation, Message, Project, User, utc_now
    from apps.api.services import memory as memory_service
    from apps.api.services.audit import record_audit_log
    from apps.api.services.budgets import record_usage
    from apps.api.services.events import event_bus
    from apps.api.services.models import model_service


class ChatBudgetExceededError(Exception):
    """Raised when a chat completion exceeds an active spending cap."""


async def _resolve_agent_uuid(
    db: AsyncSession,
    agent_ref: str | None,
) -> tuple[uuid.UUID | None, str | None]:
    if not agent_ref:
        return None, None
    parsed_uuid: uuid.UUID | None = None
    try:
        parsed_uuid = uuid.UUID(agent_ref)
    except ValueError:
        parsed_uuid = None

    if parsed_uuid is not None:
        res = await db.execute(select(Agent).where(Agent.id == parsed_uuid))
    else:
        res = await db.execute(select(Agent).where(Agent.slug == agent_ref))
    agent = res.scalar_one_or_none()
    if agent is None:
        return None, agent_ref
    return agent.id, agent.slug


async def create_chat_turn(
    db: AsyncSession,
    *,
    user: User,
    message_text: str,
    model_id: str = "auto",
    conversation_id: str | None = None,
    agent_ref: str | None = None,
    title: str | None = None,
    project_id: str | None = None,
) -> dict:
    """Persist a user message, route through ModelRouter -> LiteLLMGatewayAdapter, and persist reply."""
    agent_uuid, agent_slug = await _resolve_agent_uuid(db, agent_ref)
    request_id = f"req_{uuid4().hex[:12]}"

    conv: Conversation | None = None
    if conversation_id:
        try:
            conv_uuid = uuid.UUID(conversation_id)
        except ValueError:
            conv_uuid = None
        if conv_uuid is not None:
            res = await db.execute(
                select(Conversation)
                .options(selectinload(Conversation.messages))
                .where(
                    Conversation.id == conv_uuid,
                    Conversation.owner_id == user.id,
                )
            )
            conv = res.scalar_one_or_none()

    resolved_project_uuid: uuid.UUID | None = conv.project_id if conv is not None else None
    if project_id:
        try:
            candidate_uuid = uuid.UUID(str(project_id))
        except ValueError:
            candidate_uuid = None
        visible_project = (Project.owner_id == user.id) | (Project.owner_id.is_(None))
        if candidate_uuid is not None:
            project_row = (
                await db.execute(
                    select(Project.id).where(Project.id == candidate_uuid, visible_project)
                )
            ).scalar_one_or_none()
            if project_row is not None:
                resolved_project_uuid = project_row
        else:
            project_row = (
                await db.execute(
                    select(Project.id).where(Project.slug == str(project_id), visible_project)
                )
            ).scalar_one_or_none()
            if project_row is not None:
                resolved_project_uuid = project_row
    resolved_project_id = str(resolved_project_uuid) if resolved_project_uuid else None

    if conv is None:
        derived_title = (title or message_text.strip().splitlines()[0])[:80] or "New Conversation"
        conv = Conversation(
            owner_id=user.id,
            project_id=resolved_project_uuid,
            title=derived_title,
            default_model_id=model_id,
            default_agent_id=agent_uuid,
            status="active",
            scope="personal",
        )
        db.add(conv)
        await db.flush()
        history_messages: list[ChatMessage] = []
    else:
        if resolved_project_uuid is not None and conv.project_id is None:
            conv.project_id = resolved_project_uuid
        history_messages = [
            ChatMessage(role=m.role, content=m.content)
            for m in conv.messages[-10:]
            if m.role in ("system", "user", "assistant")
        ]

    user_msg = Message(
        conversation_id=conv.id,
        user_id=user.id,
        agent_id=agent_uuid,
        role="user",
        content=message_text,
        model_id=model_id,
        status="completed",
        scope="conversation",
    )
    db.add(user_msg)
    await db.flush()

    memory_context = ""
    try:
        retrieved_memories = await memory_service.build_chat_memory_context(
            db,
            owner_id=str(user.id),
            query=message_text,
            project_id=resolved_project_id,
            limit=5,
        )
        memory_context = memory_service.format_memory_context(retrieved_memories)
    except Exception:  # pragma: no cover - memory retrieval must never break chat
        memory_context = ""

    gateway_request = ModelRequest(
        model=model_id or "auto",
        messages=[*history_messages, ChatMessage(role="user", content=message_text)],
        system_prompt=memory_context or None,
        user=str(user.id),
        request_id=request_id,
    )
    constraints = RoutingConstraints(
        preferred_model_id=None if (not model_id or model_id == "auto") else model_id,
        budget_context={
            "owner_id": str(user.id),
            "agent_id": agent_slug,
            "project_id": project_id,
            "request_id": request_id,
        },
    )

    routed_model = model_id
    fallback_used = False
    routing_reason: str | None = None
    cost_usd = 0.0
    latency_ms: float | None = None
    provider_status = "ok"

    try:
        gw_response, decision = await model_service.route_and_generate(
            db,
            request=gateway_request,
            constraints=constraints,
        )
        routed_model = gw_response.model
        fallback_used = gw_response.fallback_used
        routing_reason = decision.reason if decision else None
        cost_usd = float(gw_response.cost_usd)
        latency_ms = float(gw_response.latency_ms)
        assistant_content = gw_response.content
        token_usage = {
            "prompt_tokens": gw_response.prompt_tokens,
            "completion_tokens": gw_response.completion_tokens,
            "total_tokens": gw_response.total_tokens,
        }
        await record_usage(
            db,
            owner_id=user.id,
            model_id=routed_model,
            provider=gw_response.provider,
            prompt_tokens=gw_response.prompt_tokens,
            completion_tokens=gw_response.completion_tokens,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
            fallback_used=fallback_used,
            status="success",
            request_id=request_id,
            agent_id=agent_slug,
            project_id=project_id,
        )
    except BudgetExceededError as exc:
        await record_usage(
            db,
            owner_id=user.id,
            model_id=model_id,
            provider="router",
            status="budget_exceeded",
            error_message=str(exc),
            request_id=request_id,
            agent_id=agent_slug,
            project_id=project_id,
        )
        await db.commit()
        raise ChatBudgetExceededError(str(exc)) from exc
    except (ProviderUnavailableError, NoAvailableModelError) as exc:
        provider_status = "degraded"
        routing_reason = str(exc)
        prompt_tokens = max(1, len(message_text.split()))
        assistant_content = (
            f"[Provider unavailable] No live model provider responded for '{model_id}'. "
            f"Configure OPENAI_API_KEY, ANTHROPIC_API_KEY, LiteLLM proxy, or local Ollama to generate live responses. "
            f"Detail: {exc}"
        )
        completion_tokens = max(1, len(assistant_content.split()))
        token_usage = {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        }
        await record_usage(
            db,
            owner_id=user.id,
            model_id=routed_model,
            provider="litellm",
            prompt_tokens=0,
            completion_tokens=0,
            cost_usd=0.0,
            fallback_used=False,
            status="provider_unavailable",
            error_message=str(exc),
            request_id=request_id,
            agent_id=agent_slug,
            project_id=project_id,
        )

    assistant_msg = Message(
        conversation_id=conv.id,
        user_id=user.id,
        agent_id=agent_uuid,
        role="assistant",
        content=assistant_content,
        model_id=routed_model,
        token_usage=token_usage,
        latency_ms=round(latency_ms) if latency_ms is not None else None,
        status="completed" if provider_status == "ok" else "degraded",
        scope="conversation",
    )
    db.add(assistant_msg)
    conv.updated_at = utc_now()
    await db.flush()

    await event_bus.emit(
        "chat.message.created",
        agent_id=agent_slug,
        payload={
            "conversation_id": str(conv.id),
            "user_message_id": str(user_msg.id),
            "message_id": str(assistant_msg.id),
            "model_id": routed_model,
            "requested_model_id": model_id,
            "fallback_used": fallback_used,
            "provider_status": provider_status,
            "cost_usd": cost_usd,
            "content": assistant_content,
        },
    )

    turn_messages: list[dict[str, str]] = [
        {"role": m.role, "content": str(m.content)}
        for m in history_messages[-4:]
        if m.role in ("user", "assistant") and m.content
    ]
    turn_messages.append({"role": "user", "content": message_text})
    if provider_status == "ok":
        turn_messages.append({"role": "assistant", "content": assistant_content})
    try:
        await memory_service.extract_conversation_memories(
            db,
            owner_id=str(user.id),
            conversation_id=str(conv.id),
            messages=turn_messages,
            project_id=resolved_project_id,
        )
    except Exception:  # pragma: no cover - memory extraction must never break chat
        pass

    return {
        "conversation_id": str(conv.id),
        "message_id": str(assistant_msg.id),
        "user_message_id": str(user_msg.id),
        "content": assistant_content,
        "model_id": routed_model,
        "routed_model_id": routed_model,
        "fallback_used": fallback_used,
        "routing_reason": routing_reason,
        "cost_usd": cost_usd,
        "provider_status": provider_status,
        "agent_id": agent_slug,
        "token_usage": token_usage,
    }


async def list_user_conversations(db: AsyncSession, user: User) -> list[dict]:
    """List conversations owned by the user along with message counts."""
    count_subq = (
        select(Message.conversation_id, func.count(Message.id).label("msg_count"))
        .group_by(Message.conversation_id)
        .subquery()
    )
    stmt = (
        select(Conversation, func.coalesce(count_subq.c.msg_count, 0))
        .outerjoin(count_subq, Conversation.id == count_subq.c.conversation_id)
        .where(Conversation.owner_id == user.id)
        .order_by(Conversation.updated_at.desc())
    )
    rows = (await db.execute(stmt)).all()
    return [
        {
            "id": str(conv.id),
            "title": conv.title,
            "status": conv.status,
            "default_model_id": conv.default_model_id,
            "default_agent_id": str(conv.default_agent_id) if conv.default_agent_id else None,
            "message_count": int(msg_count),
            "created_at": conv.created_at,
            "updated_at": conv.updated_at,
        }
        for conv, msg_count in rows
    ]


async def get_conversation_detail(
    db: AsyncSession,
    user: User,
    conversation_id: uuid.UUID,
) -> dict | None:
    """Fetch a single conversation and its ordered messages."""
    stmt = (
        select(Conversation)
        .options(selectinload(Conversation.messages))
        .where(Conversation.id == conversation_id, Conversation.owner_id == user.id)
    )
    conv = (await db.execute(stmt)).scalar_one_or_none()
    if conv is None:
        return None
    return {
        "id": str(conv.id),
        "title": conv.title,
        "status": conv.status,
        "default_model_id": conv.default_model_id,
        "default_agent_id": str(conv.default_agent_id) if conv.default_agent_id else None,
        "messages": [
            {
                "id": str(m.id),
                "conversation_id": str(m.conversation_id),
                "role": m.role,
                "content": m.content,
                "model_id": m.model_id,
                "agent_id": str(m.agent_id) if m.agent_id else None,
                "token_usage": m.token_usage,
                "created_at": m.created_at,
            }
            for m in conv.messages
        ],
        "created_at": conv.created_at,
        "updated_at": conv.updated_at,
    }


async def delete_user_conversation(
    db: AsyncSession,
    user: User,
    conversation_id: uuid.UUID,
) -> bool:
    """Delete a conversation owned by the user and emit an event."""
    stmt = select(Conversation).where(
        Conversation.id == conversation_id,
        Conversation.owner_id == user.id,
    )
    conv = (await db.execute(stmt)).scalar_one_or_none()
    if conv is None:
        return False

    await db.delete(conv)
    await db.flush()
    await record_audit_log(
        db,
        action="chat.conversation.delete",
        resource=f"conversation:{conversation_id}",
        actor_id=str(user.id),
        user_id=user.id,
    )
    await event_bus.emit(
        "chat.conversation.deleted",
        payload={"conversation_id": str(conversation_id)},
    )
    return True
