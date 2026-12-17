"""Nexus OS — Real-Time Events Router (SSE + WebSocket)."""

from __future__ import annotations

import asyncio
from contextlib import suppress

from fastapi import APIRouter, Depends, Query, Request, WebSocket, WebSocketDisconnect, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts import RealtimeEvent

try:
    from auth.dependencies import AuthContext, authenticate_websocket, get_current_auth
    from database import get_db
    from schemas.events import EventListResponse, EventPublishRequest
    from services.events import event_bus, format_sse
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, authenticate_websocket, get_current_auth
    from apps.api.database import get_db
    from apps.api.schemas.events import EventListResponse, EventPublishRequest
    from apps.api.services.events import event_bus, format_sse

router = APIRouter()


@router.get("", response_model=EventListResponse)
@router.get("/", response_model=EventListResponse, include_in_schema=False)
async def list_recent_events(
    limit: int = Query(default=50, ge=1, le=200),
    _auth: AuthContext = Depends(get_current_auth),
) -> EventListResponse:
    """Return recent real-time events from the in-memory ring buffer."""
    events = event_bus.recent_events(limit=limit)
    return EventListResponse(events=events, total=len(events))


@router.post("/publish")
async def publish_event(
    payload: EventPublishRequest,
    _auth: AuthContext = Depends(get_current_auth),
) -> dict:
    """Publish a real-time event onto the event bus."""
    return await event_bus.emit(
        payload.event_type,
        payload=payload.payload,
        task_id=payload.task_id,
        agent_id=payload.agent_id,
    )


@router.get("/stream")
async def stream_events(
    request: Request,
    once: bool = Query(default=False, description="Emit initial/queued events and close immediately"),
    last_event_id: str | None = Query(default=None),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """Protected Server-Sent Events (SSE) stream for one-way real-time updates."""
    # Release any DB transaction locks before entering the streaming loop.
    await db.commit()
    since_id = last_event_id or request.headers.get("last-event-id")

    async def event_generator():
        async with event_bus.subscribe(since_event_id=since_id) as queue:
            connected_event = RealtimeEvent(
                event_type="system.connected",
                payload={"user_id": str(auth.user.id), "transport": "sse"},
            ).to_wire_dict()
            yield format_sse(connected_event)
            if once:
                for item in event_bus.recent_events(limit=20, since_event_id=since_id):
                    yield format_sse(item)
                return

            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield format_sse(event)
                except TimeoutError:
                    yield ": keep-alive\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.websocket("/ws")
async def events_websocket(websocket: WebSocket) -> None:
    """Protected bidirectional WebSocket endpoint for real-time Nexus OS events."""
    auth = await authenticate_websocket(websocket)
    if auth is None:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Unauthorized")
        return

    await websocket.accept()
    async with event_bus.subscribe() as queue:
        connected_event = RealtimeEvent(
            event_type="system.connected",
            payload={"user_id": str(auth.user.id), "transport": "websocket"},
        ).to_wire_dict()
        await websocket.send_json(connected_event)

        async def writer() -> None:
            while True:
                event = await queue.get()
                await websocket.send_json(event)

        writer_task = asyncio.create_task(writer())
        try:
            while True:
                incoming = await websocket.receive_json()
                msg_type = incoming.get("event_type") or incoming.get("type") or "client.message"
                if msg_type == "ping":
                    pong = RealtimeEvent(
                        event_type="system.pong",
                        payload={"user_id": str(auth.user.id)},
                    ).to_wire_dict()
                    await websocket.send_json(pong)
                else:
                    await event_bus.emit(
                        msg_type,
                        payload=incoming.get("payload") or incoming,
                        task_id=incoming.get("task_id"),
                        agent_id=incoming.get("agent_id"),
                    )
        except WebSocketDisconnect:
            pass
        finally:
            writer_task.cancel()
            with suppress(asyncio.CancelledError):
                await writer_task
