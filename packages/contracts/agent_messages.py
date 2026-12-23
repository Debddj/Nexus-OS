"""Nexus OS — Structured Agent Communication Contracts (Improvement 4).

Messages are durably appended to a shared event log (JSONL by default) so they
survive process restarts and can be inspected across workers. The store is an
interface so a PostgreSQL table or Redis Stream implementation can replace the
file log without changing callers.

Delivery is at-least-once with idempotent consumption: every message carries a
stable ``message_id`` and each ``(message_id, consumer_id)`` pair is recorded
once, so a duplicated delivery cannot be executed twice.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class AgentMessageType(str, Enum):
    TASK_ASSIGNMENT = "task_assignment"
    STATUS_UPDATE = "status_update"
    ARTIFACT_READY = "artifact_ready"
    REVIEW_REQUEST = "review_request"
    REVIEW_REPORT = "review_report"
    ESCALATION = "escalation"
    APPROVAL_REQUEST = "approval_request"
    APPROVAL_DECISION = "approval_decision"


class AgentMessageStatus(str, Enum):
    PENDING = "pending"
    ACKNOWLEDGED = "acknowledged"
    PROCESSED = "processed"
    FAILED = "failed"
    EXPIRED = "expired"


class AgentMessage(BaseModel):
    """Structured inter-agent contract replacing free-form conversational transcripts."""

    model_config = ConfigDict(extra="forbid")

    message_id: str = Field(default_factory=lambda: f"MSG_{uuid4().hex[:8].upper()}")
    correlation_id: str | None = None
    sender: str
    recipient: str
    message_type: AgentMessageType
    project_id: str | None = None
    task_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    status: AgentMessageStatus = AgentMessageStatus.PENDING
    acknowledged_at: datetime | None = None
    processed_at: datetime | None = None
    retry_count: int = 0
    expires_at: datetime | None = None
    last_error: str | None = None


class AgentMessageStore(Protocol):
    def add(self, message: AgentMessage) -> bool: ...

    def get(self, message_id: str) -> AgentMessage | None: ...

    def update(self, message: AgentMessage) -> None: ...

    def list_messages(self) -> list[AgentMessage]: ...

    def mark_processed(self, message_id: str, consumer_id: str) -> bool: ...

    def is_processed(self, message_id: str, consumer_id: str) -> bool: ...


def _default_message_log() -> Path:
    env_path = os.environ.get("NEXUS_MESSAGE_LOG")
    if env_path:
        return Path(env_path)
    return Path(__file__).resolve().parents[2] / "storage" / "messaging" / "agent_messages.jsonl"


class InMemoryMessageStore:
    """Volatile store for tests or single-process usage."""

    def __init__(self) -> None:
        self._messages: dict[str, AgentMessage] = {}
        self._processed: set[tuple[str, str]] = set()

    def add(self, message: AgentMessage) -> bool:
        if message.message_id in self._messages:
            return False
        self._messages[message.message_id] = message
        return True

    def get(self, message_id: str) -> AgentMessage | None:
        return self._messages.get(message_id)

    def update(self, message: AgentMessage) -> None:
        if message.message_id not in self._messages:
            raise KeyError(message.message_id)
        self._messages[message.message_id] = message

    def list_messages(self) -> list[AgentMessage]:
        return sorted(self._messages.values(), key=lambda m: (m.timestamp, m.message_id))

    def mark_processed(self, message_id: str, consumer_id: str) -> bool:
        key = (message_id, consumer_id)
        if key in self._processed:
            return False
        self._processed.add(key)
        msg = self._messages.get(message_id)
        if msg is not None:
            now = datetime.now(UTC)
            self._messages[message_id] = msg.model_copy(
                update={
                    "status": AgentMessageStatus.PROCESSED,
                    "acknowledged_at": msg.acknowledged_at or now,
                    "processed_at": now,
                }
            )
        return True

    def is_processed(self, message_id: str, consumer_id: str) -> bool:
        return (message_id, consumer_id) in self._processed


class JsonlMessageStore:
    """Append-only JSONL event log shared across processes (single-host file)."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._messages: dict[str, AgentMessage] = {}
        self._processed: set[tuple[str, str]] = set()
        self._loaded_stat: tuple[int, int] | None = None
        self._load()

    def _stat_key(self) -> tuple[int, int] | None:
        try:
            st = self.path.stat()
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def _refresh_if_changed(self) -> None:
        current = self._stat_key()
        if current == self._loaded_stat:
            return
        self._load()

    def _load(self) -> None:
        self._messages = {}
        self._processed = set()
        stat_key = self._stat_key()
        if stat_key is None:
            self._loaded_stat = None
            return
        with self.path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                kind = event.get("kind")
                if kind in ("message", "update"):
                    try:
                        msg = AgentMessage.model_validate(event["message"])
                    except (KeyError, ValueError):
                        continue
                    self._messages[msg.message_id] = msg
                elif kind == "receipt":
                    mid = event.get("message_id")
                    cid = event.get("consumer_id")
                    if mid and cid:
                        self._processed.add((mid, cid))
        self._loaded_stat = self._stat_key()

    def _append(self, event: dict[str, Any]) -> None:
        line = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            self._loaded_stat = self._stat_key()

    def add(self, message: AgentMessage) -> bool:
        with self._lock:
            self._refresh_if_changed()
            if message.message_id in self._messages:
                return False
            self._messages[message.message_id] = message
            self._append({"kind": "message", "message": message.model_dump(mode="json")})
        return True

    def get(self, message_id: str) -> AgentMessage | None:
        with self._lock:
            self._refresh_if_changed()
            return self._messages.get(message_id)

    def update(self, message: AgentMessage) -> None:
        with self._lock:
            self._refresh_if_changed()
            if message.message_id not in self._messages:
                raise KeyError(message.message_id)
            self._messages[message.message_id] = message
            self._append({"kind": "update", "message": message.model_dump(mode="json")})

    def list_messages(self) -> list[AgentMessage]:
        with self._lock:
            self._refresh_if_changed()
            return sorted(self._messages.values(), key=lambda m: (m.timestamp, m.message_id))

    def mark_processed(self, message_id: str, consumer_id: str) -> bool:
        key = (message_id, consumer_id)
        with self._lock:
            self._refresh_if_changed()
            if key in self._processed:
                return False
            self._processed.add(key)
            now = datetime.now(UTC)
            self._append(
                {
                    "kind": "receipt",
                    "message_id": message_id,
                    "consumer_id": consumer_id,
                    "processed_at": now.isoformat(),
                }
            )
            msg = self._messages.get(message_id)
            if msg is not None:
                updated = msg.model_copy(
                    update={
                        "status": AgentMessageStatus.PROCESSED,
                        "acknowledged_at": msg.acknowledged_at or now,
                        "processed_at": now,
                    }
                )
                self._messages[message_id] = updated
                self._append({"kind": "update", "message": updated.model_dump(mode="json")})
        return True

    def is_processed(self, message_id: str, consumer_id: str) -> bool:
        with self._lock:
            self._refresh_if_changed()
            return (message_id, consumer_id) in self._processed


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


class AgentMessageBus:
    """Durable, inspectable bus for structured AgentMessage exchanges."""

    def __init__(
        self,
        store: AgentMessageStore | None = None,
        *,
        max_retries: int = 3,
    ) -> None:
        self.store: AgentMessageStore = store or JsonlMessageStore(_default_message_log())
        self.max_retries = max_retries

    @staticmethod
    def _is_expired(msg: AgentMessage, now: datetime | None = None) -> bool:
        if msg.expires_at is None:
            return False
        current = now or datetime.now(UTC)
        return _as_utc(msg.expires_at) <= current

    def _visible(self, msg: AgentMessage, *, include_expired: bool = False) -> bool:
        if self._is_expired(msg):
            if not include_expired and msg.status != AgentMessageStatus.EXPIRED:
                expired = msg.model_copy(update={"status": AgentMessageStatus.EXPIRED})
                self.store.update(expired)
            return include_expired
        return True

    def send(self, msg: AgentMessage) -> AgentMessage:
        """Persist a message idempotently; duplicate message_ids return the original."""
        if not self.store.add(msg):
            existing = self.store.get(msg.message_id)
            if existing is not None:
                return existing
        return msg

    def get(self, message_id: str) -> AgentMessage | None:
        return self.store.get(message_id)

    def inbox(self, recipient: str, *, include_processed: bool = False) -> list[AgentMessage]:
        items: list[AgentMessage] = []
        for msg in self.store.list_messages():
            if msg.recipient != recipient:
                continue
            if not self._visible(msg):
                continue
            if not include_processed and msg.status in (
                AgentMessageStatus.PROCESSED,
                AgentMessageStatus.FAILED,
                AgentMessageStatus.EXPIRED,
            ):
                continue
            items.append(msg)
        return items

    def history(
        self,
        *,
        project_id: str | None = None,
        task_id: str | None = None,
        correlation_id: str | None = None,
        recipient: str | None = None,
        include_expired: bool = False,
    ) -> list[AgentMessage]:
        items = self.store.list_messages()
        if project_id is not None:
            items = [m for m in items if m.project_id == project_id]
        if task_id is not None:
            items = [m for m in items if m.task_id == task_id]
        if correlation_id is not None:
            items = [m for m in items if m.correlation_id == correlation_id]
        if recipient is not None:
            items = [m for m in items if m.recipient == recipient]
        if not include_expired:
            items = [m for m in items if not self._is_expired(m)]
        return items

    def consume(
        self,
        recipient: str,
        *,
        consumer_id: str | None = None,
        message_id: str | None = None,
    ) -> AgentMessage | None:
        """Claim and mark one message processed; repeated delivery returns None."""
        consumer = consumer_id or recipient
        candidates = self.inbox(recipient)
        if message_id is not None:
            candidates = [m for m in candidates if m.message_id == message_id]
        for msg in candidates:
            if self.store.is_processed(msg.message_id, consumer):
                continue
            if self.store.mark_processed(msg.message_id, consumer):
                return self.store.get(msg.message_id)
        return None

    def acknowledge(self, message_id: str, *, consumer_id: str) -> bool:
        """Explicitly acknowledge/process a message idempotently."""
        return self.store.mark_processed(message_id, consumer_id)

    def nack(self, message_id: str, *, error: str | None = None) -> AgentMessage:
        """Record a failed processing attempt and requeue until max_retries is reached."""
        msg = self.store.get(message_id)
        if msg is None:
            raise KeyError(message_id)
        retry_count = msg.retry_count + 1
        status = (
            AgentMessageStatus.FAILED
            if retry_count >= self.max_retries
            else AgentMessageStatus.PENDING
        )
        updated = msg.model_copy(
            update={"retry_count": retry_count, "status": status, "last_error": error}
        )
        self.store.update(updated)
        return updated

    def iter_messages(self) -> Iterator[AgentMessage]:
        return iter(self.store.list_messages())
