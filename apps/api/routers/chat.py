"""Nexus OS — Chat Router (DB-backed conversations + protected WebSocket)."""

from __future__ import annotations

import asyncio
import uuid
from contextlib import suppress

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect, status
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts import RealtimeEvent

try:
    from auth.dependencies import AuthContext, authenticate_websocket, get_current_auth
    from database import db_manager, get_db
    from schemas.chat import (
        ChatRequest,
        ChatResponse,
        ConversationDetail,
        ConversationSummary,
    )
    from schemas.common import DeleteResponse
    from services.chat import (
        ChatBudgetExceededError,
        create_chat_turn,
        delete_user_conversation,
        get_conversation_detail,
        list_user_conversations,
    )
    from services.events import event_bus
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, authenticate_websocket, get_current_auth
    from apps.api.database import db_manager, get_db
    from apps.api.schemas.chat import (
        ChatRequest,
        ChatResponse,
        ConversationDetail,
        ConversationSummary,
    )
    from apps.api.schemas.common import DeleteResponse
    from apps.api.services.chat import (
        ChatBudgetExceededError,
        create_chat_turn,
        delete_user_conversation,
        get_conversation_detail,
        list_user_conversations,
    )
    from apps.api.services.events import event_bus

router = APIRouter()


@router.post("/completions", response_model=ChatResponse)
async def chat_completion(
    request: ChatRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> ChatResponse:
    """Persist user message + gateway-routed assistant response and emit real-time event."""
    try:
        result = await create_chat_turn(
            db,
            user=auth.user,
            message_text=request.message,
            model_id=request.model_id,
            conversation_id=request.conversation_id,
            agent_ref=request.agent_id,
            title=request.title,
            project_id=request.project_id,
        )
    except ChatBudgetExceededError as exc:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=str(exc)) from exc
    return ChatResponse(**result)


@router.get("/conversations", response_model=list[ConversationSummary])
async def list_conversations(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[ConversationSummary]:
    """List all conversations for the authenticated user."""
    items = await list_user_conversations(db, auth.user)
    return [ConversationSummary(**item) for item in items]


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(
    conversation_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> ConversationDetail:
    """Get a conversation and all persisted messages."""
    try:
        conv_uuid = uuid.UUID(conversation_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found") from exc

    detail = await get_conversation_detail(db, auth.user, conv_uuid)
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return ConversationDetail(**detail)


@router.delete("/conversations/{conversation_id}", response_model=DeleteResponse)
async def delete_conversation(
    conversation_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> DeleteResponse:
    """Delete a conversation and its messages."""
    try:
        conv_uuid = uuid.UUID(conversation_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found") from exc

    deleted = await delete_user_conversation(db, auth.user, conv_uuid)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return DeleteResponse(deleted=True, id=conversation_id)


@router.websocket("/ws")
async def chat_websocket(websocket: WebSocket) -> None:
    """Protected bidirectional WebSocket endpoint for streaming chat and live events."""
    auth = await authenticate_websocket(websocket)
    if auth is None:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Unauthorized")
        return

    await websocket.accept()
    async with event_bus.subscribe() as queue:
        connected = RealtimeEvent(
            event_type="system.connected",
            payload={"user_id": str(auth.user.id), "transport": "chat_ws"},
        ).to_wire_dict()
        await websocket.send_json(connected)

        async def writer() -> None:
            while True:
                event = await queue.get()
                await websocket.send_json(event)

        writer_task = asyncio.create_task(writer())
        try:
            while True:
                data = await websocket.receive_json()
                payload = data.get("payload") if isinstance(data.get("payload"), dict) else data
                msg_type = data.get("event_type") or data.get("type")

                if msg_type == "ping":
                    pong = RealtimeEvent(
                        event_type="system.pong",
                        payload={"user_id": str(auth.user.id)},
                    ).to_wire_dict()
                    await websocket.send_json(pong)
                    continue

                message_text = str(payload.get("message") or "").strip()
                if not message_text:
                    continue

                model_id = str(payload.get("model_id") or "claude-sonnet-4")
                conversation_id = payload.get("conversation_id")
                agent_id = payload.get("agent_id")

                try:
                    async with db_manager.session() as db:
                        turn = await create_chat_turn(
                            db,
                            user=auth.user,
                            message_text=message_text,
                            model_id=model_id,
                            conversation_id=conversation_id,
                            agent_ref=agent_id,
                        )
                except ChatBudgetExceededError as exc:
                    err_evt = RealtimeEvent(
                        event_type="chat.error",
                        agent_id=agent_id,
                        payload={"error": str(exc), "code": "budget_exceeded"},
                    ).to_wire_dict()
                    await websocket.send_json(err_evt)
                    continue

                await event_bus.emit(
                    "chat.token",
                    agent_id=agent_id,
                    payload={
                        "conversation_id": turn["conversation_id"],
                        "message_id": turn["message_id"],
                        "token": turn["content"],
                    },
                )
                await event_bus.emit(
                    "chat.done",
                    agent_id=agent_id,
                    payload={
                        "conversation_id": turn["conversation_id"],
                        "message_id": turn["message_id"],
                        "model_id": turn["model_id"],
                        "token_usage": turn["token_usage"],
                    },
                )
        except WebSocketDisconnect:
            pass
        finally:
            writer_task.cancel()
            with suppress(asyncio.CancelledError):
                await writer_task
