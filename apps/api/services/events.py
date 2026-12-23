"""Nexus OS — Real-Time Event Bus for SSE and WebSocket broadcasting."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

from packages.contracts import EventEnvelope, RealtimeEvent


class EventBus:
    """In-process async pub/sub event bus for real-time Nexus OS events."""

    def __init__(self, history_limit: int = 200) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._history: deque[dict[str, Any]] = deque(maxlen=history_limit)
        self._lock = asyncio.Lock()

    async def publish(
        self,
        event: RealtimeEvent | EventEnvelope | dict[str, Any],
    ) -> dict[str, Any]:
        """Normalize an event to the standard wire schema and broadcast it."""
        if isinstance(event, RealtimeEvent):
            wire = event.to_wire_dict()
        elif isinstance(event, EventEnvelope):
            wire = event.to_realtime_dict()
        else:
            normalized = RealtimeEvent(
                event_id=str(event.get("event_id") or f"evt_{uuid4().hex[:12]}"),
                event_type=str(event["event_type"]),
                task_id=event.get("task_id"),
                agent_id=event.get("agent_id"),
                payload=dict(event.get("payload") or {}),
                **({"timestamp": event["timestamp"]} if event.get("timestamp") else {}),
            )
            wire = normalized.to_wire_dict()

        async with self._lock:
            self._history.append(wire)
            subscribers = list(self._subscribers)

        for queue in subscribers:
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(wire)
            except asyncio.QueueFull:
                pass

        return wire

    async def emit(
        self,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        task_id: str | None = None,
        agent_id: str | None = None,
        event_id: str | None = None,
    ) -> dict[str, Any]:
        """Construct and publish a standard RealtimeEvent."""
        event = RealtimeEvent(
            event_id=event_id or f"evt_{uuid4().hex[:12]}",
            event_type=event_type,
            task_id=task_id,
            agent_id=agent_id,
            payload=payload or {},
        )
        return await self.publish(event)

    def recent_events(self, limit: int = 50, since_event_id: str | None = None) -> list[dict[str, Any]]:
        """Return recent events from the in-memory ring buffer."""
        events = list(self._history)
        if since_event_id:
            for idx, item in enumerate(events):
                if item.get("event_id") == since_event_id:
                    events = events[idx + 1 :]
                    break
        if limit > 0:
            return events[-limit:]
        return events

    @asynccontextmanager
    async def subscribe(
        self,
        *,
        max_queue_size: int = 256,
        since_event_id: str | None = None,
    ) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        """Subscribe to real-time events with automatic cleanup."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=max_queue_size)
        async with self._lock:
            if since_event_id:
                for past_event in self.recent_events(limit=100, since_event_id=since_event_id):
                    if not queue.full():
                        queue.put_nowait(past_event)
            self._subscribers.add(queue)
        try:
            yield queue
        finally:
            async with self._lock:
                self._subscribers.discard(queue)

    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def clear_history(self) -> None:
        self._history.clear()


def format_sse(event: dict[str, Any]) -> str:
    """Format an event dictionary as a standard Server-Sent Event frame."""
    event_id = event.get("event_id", "")
    data = json.dumps(event, separators=(",", ":"))
    return f"id: {event_id}\ndata: {data}\n\n"


event_bus = EventBus()
