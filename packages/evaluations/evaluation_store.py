"""Nexus OS — Durable evaluation outcome store (Phase 6.5 Stage 3).

Evaluation is authoritative and separate from execution status. Every evaluated
execution outcome is persisted so reliability audits and LangGraph recovery
loops can inspect why an objective failed and which recovery was recommended.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from pydantic import ConfigDict, Field

from packages.evaluations.dev_loop import DevEvaluationRecord


class StoredEvaluation(DevEvaluationRecord):
    """Persisted evaluation outcome joined to the unified execution that produced it."""

    model_config = ConfigDict(extra="forbid")

    execution_id: str | None = None
    owner_id: str | None = None
    correlation_id: str | None = None
    stored_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


EvaluationRecord = StoredEvaluation


class EvaluationStore(Protocol):
    def save(self, record: StoredEvaluation) -> None: ...

    def get(self, evaluation_id: str) -> StoredEvaluation | None: ...

    def list_evaluations(
        self,
        *,
        execution_id: str | None = None,
        role: str | None = None,
        passed: bool | None = None,
        correlation_id: str | None = None,
        limit: int | None = None,
    ) -> list[StoredEvaluation]: ...

    def delete(self, evaluation_id: str) -> None: ...


def default_evaluation_db_path() -> Path:
    env_path = os.environ.get("NEXUS_EVALUATION_DB")
    if env_path:
        return Path(env_path)
    # Imported lazily: packages.execution_runtime.__init__ imports
    # UnifiedExecutionManager, which imports this module.
    from packages.execution_runtime.execution_store import default_execution_db_path

    return default_execution_db_path()


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def _parse_dt(value: str | None) -> datetime:
    if not value:
        return datetime.now(UTC)
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _filter_evaluations(
    items: list[StoredEvaluation],
    *,
    execution_id: str | None = None,
    role: str | None = None,
    passed: bool | None = None,
    correlation_id: str | None = None,
    limit: int | None = None,
) -> list[StoredEvaluation]:
    if execution_id is not None:
        items = [r for r in items if r.execution_id == execution_id]
    if role is not None:
        items = [r for r in items if r.role == role]
    if passed is not None:
        items = [r for r in items if r.passed is passed]
    if correlation_id is not None:
        items = [r for r in items if r.correlation_id == correlation_id]
    items.sort(key=lambda r: r.created_at, reverse=True)
    if limit is not None:
        items = items[:limit]
    return items


class InMemoryEvaluationStore:
    """Volatile evaluation store for unit tests."""

    def __init__(self) -> None:
        self._records: dict[str, StoredEvaluation] = {}
        self._lock = threading.RLock()

    def save(self, record: StoredEvaluation) -> None:
        with self._lock:
            self._records[record.evaluation_id] = record

    def get(self, evaluation_id: str) -> StoredEvaluation | None:
        with self._lock:
            return self._records.get(evaluation_id)

    def list_evaluations(
        self,
        *,
        execution_id: str | None = None,
        role: str | None = None,
        passed: bool | None = None,
        correlation_id: str | None = None,
        limit: int | None = None,
    ) -> list[StoredEvaluation]:
        with self._lock:
            items = list(self._records.values())
        return _filter_evaluations(
            items,
            execution_id=execution_id,
            role=role,
            passed=passed,
            correlation_id=correlation_id,
            limit=limit,
        )

    def delete(self, evaluation_id: str) -> None:
        with self._lock:
            self._records.pop(evaluation_id, None)


class SQLiteEvaluationStore:
    """WAL-mode SQLite store for authoritative evaluation outcomes."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else default_evaluation_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA busy_timeout=30000")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS evaluation_outcomes (
                    evaluation_id TEXT PRIMARY KEY,
                    execution_id TEXT,
                    owner_id TEXT,
                    correlation_id TEXT,
                    role TEXT NOT NULL,
                    input_request TEXT NOT NULL,
                    expected_result TEXT NOT NULL,
                    actual_result_json TEXT,
                    evaluation TEXT NOT NULL,
                    quality_score REAL NOT NULL,
                    identified_deficiencies_json TEXT NOT NULL,
                    recovery_recommendation TEXT NOT NULL,
                    passed INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    stored_at TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> StoredEvaluation:
        return StoredEvaluation(
            evaluation_id=row["evaluation_id"],
            execution_id=row["execution_id"],
            owner_id=row["owner_id"],
            correlation_id=row["correlation_id"],
            role=row["role"],
            input_request=row["input_request"],
            expected_result=row["expected_result"],
            actual_result=json.loads(row["actual_result_json"])
            if row["actual_result_json"] is not None
            else None,
            evaluation=row["evaluation"],
            quality_score=float(row["quality_score"]),
            identified_deficiencies=json.loads(row["identified_deficiencies_json"] or "[]"),
            recovery_recommendation=row["recovery_recommendation"],
            passed=bool(row["passed"]),
            created_at=_parse_dt(row["created_at"]),
            stored_at=_parse_dt(row["stored_at"]),
        )

    def save(self, record: StoredEvaluation) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO evaluation_outcomes (
                    evaluation_id, execution_id, owner_id, correlation_id, role,
                    input_request, expected_result, actual_result_json, evaluation,
                    quality_score, identified_deficiencies_json, recovery_recommendation,
                    passed, created_at, stored_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(evaluation_id) DO UPDATE SET
                    execution_id = excluded.execution_id,
                    owner_id = excluded.owner_id,
                    correlation_id = excluded.correlation_id,
                    role = excluded.role,
                    input_request = excluded.input_request,
                    expected_result = excluded.expected_result,
                    actual_result_json = excluded.actual_result_json,
                    evaluation = excluded.evaluation,
                    quality_score = excluded.quality_score,
                    identified_deficiencies_json = excluded.identified_deficiencies_json,
                    recovery_recommendation = excluded.recovery_recommendation,
                    passed = excluded.passed,
                    created_at = excluded.created_at,
                    stored_at = excluded.stored_at
                """,
                (
                    record.evaluation_id,
                    record.execution_id,
                    record.owner_id,
                    record.correlation_id,
                    record.role,
                    record.input_request,
                    record.expected_result,
                    json.dumps(record.actual_result, ensure_ascii=False, default=str),
                    record.evaluation,
                    record.quality_score,
                    json.dumps(record.identified_deficiencies, ensure_ascii=False),
                    record.recovery_recommendation,
                    int(record.passed),
                    _iso(record.created_at),
                    _iso(record.stored_at),
                ),
            )
            self._conn.commit()

    def get(self, evaluation_id: str) -> StoredEvaluation | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM evaluation_outcomes WHERE evaluation_id = ?",
                (evaluation_id,),
            ).fetchone()
            return self._row_to_record(row) if row is not None else None

    def list_evaluations(
        self,
        *,
        execution_id: str | None = None,
        role: str | None = None,
        passed: bool | None = None,
        correlation_id: str | None = None,
        limit: int | None = None,
    ) -> list[StoredEvaluation]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM evaluation_outcomes").fetchall()
            items = [self._row_to_record(row) for row in rows]
        return _filter_evaluations(
            items,
            execution_id=execution_id,
            role=role,
            passed=passed,
            correlation_id=correlation_id,
            limit=limit,
        )

    def delete(self, evaluation_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM evaluation_outcomes WHERE evaluation_id = ?",
                (evaluation_id,),
            )
            self._conn.commit()
