"""Phase 6.5 Stage 5 — Durable inter-agent communication.

Covers SQLiteMessageStore persistence across store instances, idempotent
send/consume/acknowledge, explicit acknowledgement, retry exhaustion,
dead-letter queue handling and replay, expiry, and environment-configured paths.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from packages.contracts.agent_messages import (
    AgentMessage,
    AgentMessageBus,
    AgentMessageStatus,
    AgentMessageType,
    InMemoryMessageStore,
    JsonlMessageStore,
    SQLiteMessageStore,
)


def _message(
    message_id: str,
    *,
    sender: str = "architect",
    recipient: str = "backend_engineer",
    project_id: str | None = "PRJ-1",
    task_id: str | None = "TASK-1",
    correlation_id: str | None = "corr-1",
    message_type: AgentMessageType = AgentMessageType.TASK_ASSIGNMENT,
    payload: dict[str, Any] | None = None,
    expires_at: datetime | None = None,
) -> AgentMessage:
    return AgentMessage(
        message_id=message_id,
        correlation_id=correlation_id,
        sender=sender,
        recipient=recipient,
        message_type=message_type,
        project_id=project_id,
        task_id=task_id,
        payload=dict(payload or {"objective": "build"}),
        expires_at=expires_at,
    )


def test_sqlite_message_store_survives_restart_and_is_idempotent(tmp_path: Path) -> None:
    db_path = tmp_path / "messages.db"
    store = SQLiteMessageStore(db_path)
    bus = AgentMessageBus(store=store, max_retries=2)

    original = bus.send(_message("MSG-1", payload={"objective": "implement auth"}))
    assert original.message_id == "MSG-1"
    assert original.status == AgentMessageStatus.PENDING

    # Duplicate send returns the persisted original, never a second record.
    duplicate = bus.send(
        _message(
            "MSG-1",
            sender="someone_else",
            recipient="other_agent",
            message_type=AgentMessageType.STATUS_UPDATE,
            payload={"objective": "tampered"},
        )
    )
    assert duplicate.sender == "architect"
    assert duplicate.recipient == "backend_engineer"
    assert duplicate.payload == {"objective": "implement auth"}
    assert len(store.list_messages()) == 1

    # A brand-new store instance sees the durable message and metadata.
    fresh_store = SQLiteMessageStore(db_path)
    fresh_bus = AgentMessageBus(store=fresh_store, max_retries=2)
    loaded = fresh_bus.get("MSG-1")
    assert loaded is not None
    assert loaded.message_type == AgentMessageType.TASK_ASSIGNMENT
    assert loaded.project_id == "PRJ-1"
    assert loaded.task_id == "TASK-1"
    assert loaded.correlation_id == "corr-1"
    assert loaded.payload == {"objective": "implement auth"}
    assert fresh_bus.get("MSG-MISSING") is None
    assert [m.message_id for m in fresh_bus.inbox("backend_engineer")] == ["MSG-1"]
    assert fresh_bus.inbox("someone_else") == []
    assert [
        m.message_id
        for m in fresh_bus.history(
            project_id="PRJ-1",
            task_id="TASK-1",
            correlation_id="corr-1",
            recipient="backend_engineer",
        )
    ] == ["MSG-1"]
    assert fresh_bus.history(project_id="PRJ-OTHER") == []
    assert fresh_bus.history(task_id="TASK-OTHER") == []
    assert fresh_bus.history(correlation_id="corr-other") == []
    assert fresh_bus.history(recipient="other_agent") == []

    # Idempotent consumption: the second delivery returns None.
    consumed = fresh_bus.consume(
        "backend_engineer", consumer_id="worker-a", message_id="MSG-1"
    )
    assert consumed is not None
    assert consumed.message_id == "MSG-1"
    assert consumed.status == AgentMessageStatus.PROCESSED
    assert consumed.processed_at is not None
    assert fresh_bus.consume("backend_engineer", consumer_id="worker-a") is None
    assert fresh_bus.inbox("backend_engineer") == []
    assert [m.message_id for m in fresh_bus.inbox("backend_engineer", include_processed=True)] == [
        "MSG-1"
    ]
    assert fresh_bus.consume("backend_engineer", consumer_id="worker-b") is None
    assert bus.consume("backend_engineer", consumer_id="worker-a") is None

    receipts = fresh_store.list_receipts(message_id="MSG-1")
    assert len(receipts) == 1
    assert receipts[0]["message_id"] == "MSG-1"
    assert receipts[0]["consumer_id"] == "worker-a"
    assert receipts[0]["status"] == "processed"
    assert receipts[0]["processed_at"]
    assert store.is_processed("MSG-1", "worker-a") is True
    assert store.is_processed("MSG-1", "worker-b") is False

    # Explicit acknowledgement is idempotent per consumer.
    bus.send(_message("MSG-2"))
    assert fresh_bus.mark_acknowledged("MSG-2", consumer_id="worker-a") is True
    assert fresh_bus.mark_acknowledged("MSG-2", consumer_id="worker-a") is False
    acked = fresh_store.get("MSG-2")
    assert acked.status == AgentMessageStatus.ACKNOWLEDGED
    assert acked.acknowledged_at is not None
    assert fresh_bus.inbox("backend_engineer") == []
    assert fresh_bus.mark_acknowledged("MSG-2") is False
    with pytest.raises(KeyError):
        fresh_bus.mark_acknowledged("MSG-MISSING", consumer_id="worker-a")

    explicit = bus.send(_message("MSG-3"))
    assert fresh_bus.acknowledge(explicit.message_id, consumer_id="worker-c") is True
    assert fresh_bus.acknowledge(explicit.message_id, consumer_id="worker-c") is False
    assert fresh_store.get("MSG-3").status == AgentMessageStatus.PROCESSED
    assert fresh_store.mark_processed("MSG-3", "worker-c") is False

    # Direct store contract errors/semantics.
    assert fresh_store.add(explicit) is False
    with pytest.raises(KeyError):
        fresh_store.update(_message("MSG-UNKNOWN"))
    assert fresh_store.list_receipts() and all(
        row["message_id"] in {"MSG-1", "MSG-3"} for row in fresh_store.list_receipts()
    )

    store.close()
    fresh_store.close()


def test_sqlite_message_bus_retries_dead_letter_and_replay(tmp_path: Path) -> None:
    db_path = tmp_path / "messages.db"
    store = SQLiteMessageStore(db_path)
    bus = AgentMessageBus(store=store, max_retries=2)

    bus.send(_message("MSG-RETRY", recipient="debugger", message_type=AgentMessageType.ESCALATION))
    first = bus.nack("MSG-RETRY", error="first failure")
    assert first.retry_count == 1
    assert first.status == AgentMessageStatus.PENDING
    assert first.last_error == "first failure"
    assert [m.message_id for m in bus.inbox("debugger")] == ["MSG-RETRY"]

    second = bus.nack("MSG-RETRY", error="second failure")
    assert second.retry_count == 2
    assert second.status == AgentMessageStatus.FAILED
    assert second.last_error == "second failure"
    assert bus.inbox("debugger") == []

    fresh_store = SQLiteMessageStore(db_path)
    fresh_bus = AgentMessageBus(store=fresh_store, max_retries=2)
    persisted = fresh_bus.get("MSG-RETRY")
    assert persisted.status == AgentMessageStatus.FAILED
    assert persisted.retry_count == 2
    assert persisted.last_error == "second failure"

    # Exhausted failures can be bulk-moved into the dead-letter queue.
    assert fresh_bus.move_failed_to_dead_letter(recipient="someone_else") == []
    moved = fresh_bus.move_failed_to_dead_letter(
        recipient="debugger", project_id="PRJ-1", reason="manual review required"
    )
    assert [m.message_id for m in moved] == ["MSG-RETRY"]
    assert moved[0].status == AgentMessageStatus.DEAD_LETTER
    assert moved[0].last_error == "manual review required"
    dead = fresh_bus.dead_letters(recipient="debugger", project_id="PRJ-1")
    assert [m.message_id for m in dead] == ["MSG-RETRY"]
    assert fresh_bus.dead_letters(recipient="backend_engineer") == []
    assert fresh_bus.dead_letters(project_id="PRJ-OTHER") == []
    assert fresh_bus.inbox("debugger") == []
    # Persisted dead-letter state is visible to another instance.
    third_store = SQLiteMessageStore(db_path)
    assert [m.message_id for m in AgentMessageBus(third_store, max_retries=2).dead_letters()] == [
        "MSG-RETRY"
    ]

    # Replay resets retries and returns the message to pending delivery.
    replayed = fresh_bus.replay_dead_letter("MSG-RETRY", reset_retries=True)
    assert replayed.status == AgentMessageStatus.PENDING
    assert replayed.retry_count == 0
    assert replayed.last_error is None
    assert replayed.acknowledged_at is None
    assert replayed.processed_at is None
    assert [m.message_id for m in fresh_bus.inbox("debugger")] == ["MSG-RETRY"]

    # Replaying a non-dead-lettered message is rejected.
    fresh_bus.send(_message("MSG-PENDING"))
    with pytest.raises(ValueError):
        fresh_bus.replay_dead_letter("MSG-PENDING")
    with pytest.raises(KeyError):
        fresh_bus.replay_dead_letter("MSG-MISSING")
    with pytest.raises(KeyError):
        fresh_bus.dead_letter("MSG-MISSING")

    # Direct dead-letter transition is idempotent and preserves retry count on replay.
    fresh_bus.send(_message("MSG-DIRECT", recipient="qa_engineer"))
    one_retry = fresh_bus.nack("MSG-DIRECT", error="transient")
    assert one_retry.retry_count == 1 and one_retry.status == AgentMessageStatus.PENDING
    dl = fresh_bus.dead_letter("MSG-DIRECT", reason="operator quarantine")
    assert dl.status == AgentMessageStatus.DEAD_LETTER
    assert dl.last_error == "operator quarantine"
    again = fresh_bus.dead_letter("MSG-DIRECT", reason="ignored")
    assert again.status == AgentMessageStatus.DEAD_LETTER
    assert again.last_error == "operator quarantine"
    replayed_keep = fresh_bus.replay_dead_letter("MSG-DIRECT", reset_retries=False)
    assert replayed_keep.status == AgentMessageStatus.PENDING
    assert replayed_keep.retry_count == 1
    assert replayed_keep.last_error is None

    # Opt-in dead-letter-on-exhaustion avoids the separate failed-to-DLQ pass.
    opt_in_store = SQLiteMessageStore(tmp_path / "dlq.db")
    opt_in = AgentMessageBus(
        store=opt_in_store, max_retries=2, dead_letter_on_exhaustion=True
    )
    opt_in.send(_message("MSG-OPT", recipient="debugger"))
    still_pending = opt_in.nack("MSG-OPT", error="try again")
    assert still_pending.status == AgentMessageStatus.PENDING
    assert still_pending.retry_count == 1
    exhausted = opt_in.nack("MSG-OPT", error="exhausted")
    assert exhausted.status == AgentMessageStatus.DEAD_LETTER
    assert exhausted.retry_count == 2
    assert exhausted.last_error == "exhausted"
    fresh_opt_in_store = SQLiteMessageStore(tmp_path / "dlq.db")
    fresh_opt_in = AgentMessageBus(
        store=fresh_opt_in_store, max_retries=2, dead_letter_on_exhaustion=True
    )
    assert [m.message_id for m in fresh_opt_in.dead_letters(recipient="debugger")] == ["MSG-OPT"]
    assert fresh_opt_in.move_failed_to_dead_letter() == []
    replay_opt = fresh_opt_in.replay_dead_letter("MSG-OPT")
    assert replay_opt.status == AgentMessageStatus.PENDING
    assert replay_opt.retry_count == 0

    # max_retries=1 boundary: the first nack exhausts retries.
    max_one_store = SQLiteMessageStore(tmp_path / "max-one.db")
    max_one = AgentMessageBus(store=max_one_store, max_retries=1)
    max_one.send(_message("MSG-ONE", recipient="debugger"))
    exhausted_one = max_one.nack("MSG-ONE", error="boom")
    assert exhausted_one.retry_count == 1
    assert exhausted_one.status == AgentMessageStatus.FAILED

    store.close()
    fresh_store.close()
    third_store.close()
    opt_in_store.close()
    fresh_opt_in_store.close()
    max_one_store.close()


def test_sqlite_message_bus_expiry_marks_expired_and_persists(tmp_path: Path) -> None:
    db_path = tmp_path / "messages.db"
    store = SQLiteMessageStore(db_path)
    bus = AgentMessageBus(store=store, max_retries=2)
    now = datetime.now(UTC)

    expired = bus.send(
        _message(
            "MSG-EXPIRED",
            recipient="debugger",
            expires_at=now - timedelta(seconds=1),
        )
    )
    bus.send(
        _message(
            "MSG-FUTURE",
            recipient="qa_engineer",
            expires_at=now + timedelta(hours=1),
        )
    )
    assert expired.status == AgentMessageStatus.PENDING

    # Inbox hides expired messages and persists the EXPIRED status transition.
    assert [m.message_id for m in bus.inbox("debugger")] == []
    assert store.get("MSG-EXPIRED").status == AgentMessageStatus.EXPIRED
    assert [m.message_id for m in bus.inbox("qa_engineer")] == ["MSG-FUTURE"]

    fresh_store = SQLiteMessageStore(db_path)
    fresh_bus = AgentMessageBus(store=fresh_store, max_retries=2)
    assert fresh_store.get("MSG-EXPIRED").status == AgentMessageStatus.EXPIRED
    assert fresh_store.get("MSG-FUTURE").status == AgentMessageStatus.PENDING
    assert fresh_bus.consume("debugger", consumer_id="worker-a") is None
    consumed = fresh_bus.consume("qa_engineer", consumer_id="worker-a")
    assert consumed is not None and consumed.message_id == "MSG-FUTURE"
    assert consumed.status == AgentMessageStatus.PROCESSED

    # History hides expired by default and reveals them with include_expired.
    assert fresh_bus.history(recipient="debugger") == []
    assert fresh_bus.history(recipient="debugger", include_expired=True)[0].message_id == "MSG-EXPIRED"
    assert fresh_bus.history(include_expired=True, recipient="debugger")[0].status == (
        AgentMessageStatus.EXPIRED
    )
    # Non-expired history still works after consumption.
    assert [m.message_id for m in fresh_bus.history(recipient="qa_engineer")] == ["MSG-FUTURE"]

    store.close()
    fresh_store.close()


def test_sqlite_message_store_env_paths_and_in_memory_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "env-messages.db"
    monkeypatch.setenv("NEXUS_MESSAGE_DB", str(db_path))
    env_store = SQLiteMessageStore()
    try:
        assert env_store.db_path == db_path
        bus = AgentMessageBus(store=env_store)
        bus.send(_message("MSG-ENV"))
        assert [m.message_id for m in bus.inbox("backend_engineer")] == ["MSG-ENV"]
    finally:
        env_store.close()

    log_path = tmp_path / "env-messages.jsonl"
    monkeypatch.setenv("NEXUS_MESSAGE_LOG", str(log_path))
    default_bus = AgentMessageBus()
    assert isinstance(default_bus.store, JsonlMessageStore)
    default_bus.send(_message("MSG-JSONL"))
    reloaded = AgentMessageBus()
    assert [m.message_id for m in reloaded.inbox("backend_engineer")] == ["MSG-JSONL"]

    # InMemoryMessageStore satisfies the same underlying store contract.
    mem = InMemoryMessageStore()
    msg = _message("MSG-MEM")
    assert mem.add(msg) is True
    assert mem.add(msg) is False
    assert mem.get("MSG-MEM") == msg
    updated = msg.model_copy(update={"status": AgentMessageStatus.ACKNOWLEDGED})
    mem.update(updated)
    assert mem.get("MSG-MEM").status == AgentMessageStatus.ACKNOWLEDGED
    assert mem.mark_processed("MSG-MEM", "worker-a") is True
    assert mem.mark_processed("MSG-MEM", "worker-a") is False
    assert mem.is_processed("MSG-MEM", "worker-a") is True
    assert mem.is_processed("MSG-MEM", "worker-b") is False
    assert [m.message_id for m in mem.list_messages()] == ["MSG-MEM"]
