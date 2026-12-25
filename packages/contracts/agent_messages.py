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
import sqlite3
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
    DEAD_LETTER = "dead_letter"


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


def default_message_db_path() -> Path:
    env_path = os.environ.get("NEXUS_MESSAGE_DB")
    if env_path:
        return Path(env_path)
    return Path(__file__).resolve().parents[2] / "storage" / "messaging" / "agent_messages.db"


def _iso_or_none(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return _as_utc(parsed)


class SQLiteMessageStore:
    """Durable SQLite-backed AgentMessageStore shared across worker processes."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else default_message_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS agent_messages (
                    message_id TEXT PRIMARY KEY,
                    correlation_id TEXT,
                    sender TEXT NOT NULL,
                    recipient TEXT NOT NULL,
                    message_type TEXT NOT NULL,
                    project_id TEXT,
                    task_id TEXT,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    timestamp TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    acknowledged_at TEXT,
                    processed_at TEXT,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    expires_at TEXT,
                    last_error TEXT
                );
                CREATE INDEX IF NOT EXISTS ix_agent_messages_recipient_status
                    ON agent_messages(recipient, status);
                CREATE TABLE IF NOT EXISTS agent_message_receipts (
                    message_id TEXT NOT NULL,
                    consumer_id TEXT NOT NULL,
                    processed_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'processed',
                    PRIMARY KEY (message_id, consumer_id)
                );
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _to_row_params(message: AgentMessage) -> tuple[Any, ...]:
        return (
            message.message_id,
            message.correlation_id,
            message.sender,
            message.recipient,
            message.message_type.value,
            message.project_id,
            message.task_id,
            json.dumps(message.payload, ensure_ascii=False),
            _iso_or_none(message.timestamp) or datetime.now(UTC).isoformat(),
            message.status.value,
            _iso_or_none(message.acknowledged_at),
            _iso_or_none(message.processed_at),
            message.retry_count,
            _iso_or_none(message.expires_at),
            message.last_error,
        )

    @staticmethod
    def _row_to_message(row: sqlite3.Row) -> AgentMessage:
        return AgentMessage(
            message_id=row["message_id"],
            correlation_id=row["correlation_id"],
            sender=row["sender"],
            recipient=row["recipient"],
            message_type=AgentMessageType(row["message_type"]),
            project_id=row["project_id"],
            task_id=row["task_id"],
            payload=json.loads(row["payload_json"] or "{}"),
            timestamp=_parse_datetime(row["timestamp"]) or datetime.now(UTC),
            status=AgentMessageStatus(row["status"]),
            acknowledged_at=_parse_datetime(row["acknowledged_at"]),
            processed_at=_parse_datetime(row["processed_at"]),
            retry_count=int(row["retry_count"]),
            expires_at=_parse_datetime(row["expires_at"]),
            last_error=row["last_error"],
        )

    def add(self, message: AgentMessage) -> bool:
        with self._lock, self._conn:
            exists = self._conn.execute(
                "SELECT 1 FROM agent_messages WHERE message_id = ?",
                (message.message_id,),
            ).fetchone()
            if exists is not None:
                return False
            self._conn.execute(
                """
                INSERT INTO agent_messages (
                    message_id, correlation_id, sender, recipient, message_type,
                    project_id, task_id, payload_json, timestamp, status,
                    acknowledged_at, processed_at, retry_count, expires_at, last_error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                self._to_row_params(message),
            )
        return True

    def get(self, message_id: str) -> AgentMessage | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM agent_messages WHERE message_id = ?", (message_id,)
            ).fetchone()
        return self._row_to_message(row) if row is not None else None

    def update(self, message: AgentMessage) -> None:
        with self._lock, self._conn:
            exists = self._conn.execute(
                "SELECT 1 FROM agent_messages WHERE message_id = ?",
                (message.message_id,),
            ).fetchone()
            if exists is None:
                raise KeyError(message.message_id)
            self._conn.execute(
                """
                UPDATE agent_messages SET
                    correlation_id = ?, sender = ?, recipient = ?, message_type = ?,
                    project_id = ?, task_id = ?, payload_json = ?, timestamp = ?,
                    status = ?, acknowledged_at = ?, processed_at = ?, retry_count = ?,
                    expires_at = ?, last_error = ?
                WHERE message_id = ?
                """,
                self._to_row_params(message)[1:] + (message.message_id,),
            )

    def list_messages(self) -> list[AgentMessage]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM agent_messages ORDER BY timestamp, message_id"
            ).fetchall()
        return [self._row_to_message(row) for row in rows]

    def mark_processed(self, message_id: str, consumer_id: str) -> bool:
        now = datetime.now(UTC)
        with self._lock, self._conn:
            exists = self._conn.execute(
                "SELECT 1 FROM agent_message_receipts WHERE message_id = ? AND consumer_id = ?",
                (message_id, consumer_id),
            ).fetchone()
            if exists is not None:
                return False
            self._conn.execute(
                """
                INSERT INTO agent_message_receipts
                    (message_id, consumer_id, processed_at, status)
                VALUES (?, ?, ?, 'processed')
                """,
                (message_id, consumer_id, now.isoformat()),
            )
            row = self._conn.execute(
                "SELECT acknowledged_at FROM agent_messages WHERE message_id = ?",
                (message_id,),
            ).fetchone()
            if row is not None:
                self._conn.execute(
                    """
                    UPDATE agent_messages SET
                        status = 'processed',
                        acknowledged_at = ?,
                        processed_at = ?
                    WHERE message_id = ?
                    """,
                    (row["acknowledged_at"] or now.isoformat(), now.isoformat(), message_id),
                )
        return True

    def is_processed(self, message_id: str, consumer_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM agent_message_receipts WHERE message_id = ? AND consumer_id = ?",
                (message_id, consumer_id),
            ).fetchone()
        return row is not None

    def list_receipts(self, *, message_id: str | None = None) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if message_id is not None:
            clauses.append("message_id = ?")
            params.append(message_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT message_id, consumer_id, processed_at, status "
                f"FROM agent_message_receipts {where} ORDER BY processed_at, consumer_id",
                params,
            ).fetchall()
        return [dict(row) for row in rows]


SQLiteAgentMessageStore = SQLiteMessageStore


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
        dead_letter_on_exhaustion: bool = False,
    ) -> None:
        self.store: AgentMessageStore = store or JsonlMessageStore(_default_message_log())
        self.max_retries = max_retries
        self.dead_letter_on_exhaustion = dead_letter_on_exhaustion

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
                AgentMessageStatus.ACKNOWLEDGED,
                AgentMessageStatus.FAILED,
                AgentMessageStatus.EXPIRED,
                AgentMessageStatus.DEAD_LETTER,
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
            if msg.status in (AgentMessageStatus.ACKNOWLEDGED, AgentMessageStatus.DEAD_LETTER):
                continue
            if self.store.is_processed(msg.message_id, consumer):
                continue
            if self.store.mark_processed(msg.message_id, consumer):
                return self.store.get(msg.message_id)
        return None

    def acknowledge(self, message_id: str, *, consumer_id: str) -> bool:
        """Explicitly acknowledge/process a message idempotently."""
        return self.store.mark_processed(message_id, consumer_id)

    def mark_acknowledged(
        self, message_id: str, *, consumer_id: str | None = None
    ) -> bool:
        """Move a pending message into the acknowledged (in-flight) state once."""
        msg = self.store.get(message_id)
        if msg is None:
            raise KeyError(message_id)
        if msg.status in (
            AgentMessageStatus.ACKNOWLEDGED,
            AgentMessageStatus.PROCESSED,
            AgentMessageStatus.DEAD_LETTER,
        ):
            return False
        updated = msg.model_copy(
            update={
                "status": AgentMessageStatus.ACKNOWLEDGED,
                "acknowledged_at": datetime.now(UTC),
                "last_error": None,
            }
        )
        self.store.update(updated)
        return True

    def nack(self, message_id: str, *, error: str | None = None) -> AgentMessage:
        """Record a failed processing attempt and requeue until max_retries is reached."""
        msg = self.store.get(message_id)
        if msg is None:
            raise KeyError(message_id)
        retry_count = msg.retry_count + 1
        if retry_count >= self.max_retries:
            status = (
                AgentMessageStatus.DEAD_LETTER
                if self.dead_letter_on_exhaustion
                else AgentMessageStatus.FAILED
            )
        else:
            status = AgentMessageStatus.PENDING
        updated = msg.model_copy(
            update={"retry_count": retry_count, "status": status, "last_error": error}
        )
        self.store.update(updated)
        return updated

    def dead_letter(self, message_id: str, *, reason: str | None = None) -> AgentMessage:
        """Move a message to the dead-letter queue for manual inspection/replay."""
        msg = self.store.get(message_id)
        if msg is None:
            raise KeyError(message_id)
        if msg.status == AgentMessageStatus.DEAD_LETTER:
            return msg
        updated = msg.model_copy(
            update={
                "status": AgentMessageStatus.DEAD_LETTER,
                "last_error": reason or msg.last_error,
            }
        )
        self.store.update(updated)
        return updated

    def dead_letters(
        self,
        *,
        recipient: str | None = None,
        project_id: str | None = None,
    ) -> list[AgentMessage]:
        """List dead-lettered messages filtered by recipient and/or project."""
        items = [
            msg
            for msg in self.store.list_messages()
            if msg.status == AgentMessageStatus.DEAD_LETTER
        ]
        if recipient is not None:
            items = [msg for msg in items if msg.recipient == recipient]
        if project_id is not None:
            items = [msg for msg in items if msg.project_id == project_id]
        return items

    def move_failed_to_dead_letter(
        self,
        *,
        recipient: str | None = None,
        project_id: str | None = None,
        reason: str | None = None,
    ) -> list[AgentMessage]:
        """Bulk move exhausted FAILED messages into the dead-letter queue."""
        moved: list[AgentMessage] = []
        for msg in self.store.list_messages():
            if msg.status != AgentMessageStatus.FAILED:
                continue
            if recipient is not None and msg.recipient != recipient:
                continue
            if project_id is not None and msg.project_id != project_id:
                continue
            moved.append(self.dead_letter(msg.message_id, reason=reason or msg.last_error))
        return moved

    def replay_dead_letter(
        self, message_id: str, *, reset_retries: bool = True
    ) -> AgentMessage:
        """Requeue a dead-lettered message for another delivery attempt."""
        msg = self.store.get(message_id)
        if msg is None:
            raise KeyError(message_id)
        if msg.status != AgentMessageStatus.DEAD_LETTER:
            raise ValueError(f"Message '{message_id}' is not dead-lettered.")
        updated = msg.model_copy(
            update={
                "status": AgentMessageStatus.PENDING,
                "retry_count": 0 if reset_retries else msg.retry_count,
                "last_error": None,
                "acknowledged_at": None,
                "processed_at": None,
            }
        )
        self.store.update(updated)
        return updated

    def iter_messages(self) -> Iterator[AgentMessage]:
        return iter(self.store.list_messages())
