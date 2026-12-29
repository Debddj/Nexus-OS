"""SQLAlchemy-backed persistence for the Phase 7 Memory Manager."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, or_, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from packages.memory import (
    MemoryAccessEvent,
    MemoryRecord,
    MemoryRelationshipRecord,
    MemorySource,
    format_pgvector_literal,
)

try:
    from database.models import (
        Memory as MemoryRow,
    )
    from database.models import (
        MemoryAccessLog as MemoryAccessLogRow,
    )
    from database.models import (
        MemoryEmbedding as MemoryEmbeddingRow,
    )
    from database.models import (
        MemoryRelationship as MemoryRelationshipRow,
    )
    from database.models import (
        MemorySource as MemorySourceRow,
    )
    from database.models import User
except ImportError:  # pragma: no cover
    from apps.api.database.models import Memory as MemoryRow
    from apps.api.database.models import MemoryAccessLog as MemoryAccessLogRow
    from apps.api.database.models import MemoryEmbedding as MemoryEmbeddingRow
    from apps.api.database.models import MemoryRelationship as MemoryRelationshipRow
    from apps.api.database.models import MemorySource as MemorySourceRow
    from apps.api.database.models import User


def _as_uuid(value: str | uuid.UUID | None) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


def _new_uuid(value: str | uuid.UUID | None = None) -> uuid.UUID:
    parsed = _as_uuid(value)
    return parsed or uuid.uuid4()


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _search_text(
    content: str,
    summary: str,
    tags: list[str] | None,
    structured_data: dict[str, Any] | None = None,
) -> str:
    parts = [content or "", summary or "", " ".join(tags or [])]
    kind = (structured_data or {}).get("project_memory_kind")
    if kind:
        parts.append(str(kind))
    return " ".join(part for part in parts if part)


def _row_to_record(row: MemoryRow) -> MemoryRecord:
    return MemoryRecord(
        id=str(row.id),
        content=row.content,
        memory_type=row.memory_type or "semantic",
        metadata=dict(row.metadata_json or {}),
        summary=row.summary or "",
        structured_data=dict(row.structured_data or {}),
        source_type=row.source_type or "user",
        source_id=row.source_id,
        project_id=row.project_id,
        scope=row.scope or "personal",
        tags=list(row.tags_json or []),
        importance=row.importance,
        confidence=row.confidence,
        status=row.status or "active",
        approval_status=row.approval_status or "approved",
        expiration_at=_utc(row.expiration_at),
        last_accessed_at=_utc(row.last_accessed_at),
        access_count=int(row.access_count or 0),
        owner_id=str(row.owner_id) if row.owner_id else None,
        created_at=_utc(row.created_at),
        updated_at=_utc(row.updated_at),
    )


def _row_to_source(row: MemorySourceRow) -> MemorySource:
    return MemorySource(
        id=str(row.id),
        memory_id=str(row.memory_id),
        source_type=row.source_type,
        source_id=row.source_id,
        title=row.title or "",
        excerpt=row.excerpt or "",
        occurred_at=_utc(row.occurred_at),
        metadata=dict(row.metadata_json or {}),
        owner_id=str(row.owner_id) if row.owner_id else None,
        created_at=_utc(row.created_at),
    )


def _row_to_relationship(row: MemoryRelationshipRow) -> MemoryRelationshipRecord:
    return MemoryRelationshipRecord(
        id=str(row.id),
        source_memory_id=str(row.source_memory_id),
        target_memory_id=str(row.target_memory_id),
        relationship_type=row.relationship_type,
        confidence=row.confidence,
        rationale=row.rationale or "",
        metadata=dict(row.metadata_json or {}),
        status=row.status or "active",
        owner_id=str(row.owner_id) if row.owner_id else None,
        created_at=_utc(row.created_at),
    )


def _row_to_access_event(row: MemoryAccessLogRow) -> MemoryAccessEvent:
    return MemoryAccessEvent(
        id=str(row.id),
        memory_id=str(row.memory_id),
        access_type=row.access_type or "retrieve",
        query=row.query or "",
        score=row.score,
        context=dict(row.context_json or {}),
        accessed_at=_utc(row.accessed_at),
        owner_id=str(row.owner_id) if row.owner_id else None,
    )


class SQLAlchemyMemoryRepository:
    """Async SQLAlchemy repository used by the API and worker services."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    def _dialect(self) -> str:
        try:
            return self.db.get_bind().dialect.name
        except Exception:  # pragma: no cover - defensive for detached sessions
            return ""

    def _owner_filter(self, column: Any, owner_id: str | None) -> Any | None:
        if owner_id is None:
            return None
        owner_uuid = _as_uuid(owner_id)
        if owner_uuid is None:
            return None
        return or_(column == owner_uuid, column.is_(None))

    def _writable_owner_filter(self, column: Any, owner_id: str | None) -> Any | None:
        """Restrict mutations to owner-owned rows; global rows are read-only for owners."""
        if owner_id is None:
            return None
        owner_uuid = _as_uuid(owner_id)
        if owner_uuid is None:
            return None
        return column == owner_uuid

    async def create_memory(self, record: MemoryRecord) -> MemoryRecord:
        now = datetime.now(UTC)
        row = MemoryRow(
            id=_new_uuid(record.id),
            owner_id=_as_uuid(record.owner_id),
            content=record.content,
            summary=record.summary or record.content[:160],
            memory_type=record.memory_type,
            source_type=record.source_type,
            source_id=record.source_id,
            project_id=record.project_id,
            tags_json=list(record.tags or []),
            structured_data=dict(record.structured_data or {}),
            metadata_json=dict(record.metadata or {}),
            importance=record.importance,
            confidence=record.confidence,
            approval_status=record.approval_status,
            access_count=int(record.access_count or 0),
            last_accessed_at=_utc(record.last_accessed_at),
            expiration_at=_utc(record.expiration_at),
            search_text=_search_text(
                record.content,
                record.summary or "",
                record.tags,
                record.structured_data,
            ),
            status=record.status,
            scope=record.scope,
            created_at=_utc(record.created_at) or now,
            updated_at=_utc(record.updated_at) or now,
        )
        self.db.add(row)
        await self.db.flush()
        return _row_to_record(row)

    async def get_memory(
        self, memory_id: str, *, owner_id: str | None = None
    ) -> MemoryRecord | None:
        memory_uuid = _as_uuid(memory_id)
        if memory_uuid is None:
            return None
        conditions: list[Any] = [MemoryRow.id == memory_uuid]
        owner_condition = self._owner_filter(MemoryRow.owner_id, owner_id)
        if owner_condition is not None:
            conditions.append(owner_condition)
        row = (
            await self.db.execute(select(MemoryRow).where(*conditions))
        ).scalar_one_or_none()
        return _row_to_record(row) if row is not None else None

    async def update_memory(
        self,
        memory_id: str,
        updates: dict[str, Any],
        *,
        owner_id: str | None = None,
    ) -> MemoryRecord | None:
        memory_uuid = _as_uuid(memory_id)
        if memory_uuid is None:
            return None
        conditions: list[Any] = [MemoryRow.id == memory_uuid]
        owner_condition = self._writable_owner_filter(MemoryRow.owner_id, owner_id)
        if owner_condition is not None:
            conditions.append(owner_condition)
        row = (
            await self.db.execute(select(MemoryRow).where(*conditions))
        ).scalar_one_or_none()
        if row is None:
            return None

        mapping: dict[str, str] = {
            "content": "content",
            "summary": "summary",
            "memory_type": "memory_type",
            "source_type": "source_type",
            "source_id": "source_id",
            "project_id": "project_id",
            "scope": "scope",
            "importance": "importance",
            "confidence": "confidence",
            "status": "status",
            "approval_status": "approval_status",
            "last_accessed_at": "last_accessed_at",
            "access_count": "access_count",
            "expiration_at": "expiration_at",
        }
        text_changed = False
        for key, value in updates.items():
            if key in mapping:
                attribute = mapping[key]
                if key in ("last_accessed_at", "expiration_at"):
                    value = _utc(value)
                setattr(row, attribute, value)
                if key in ("content", "summary"):
                    text_changed = True
            elif key == "tags":
                row.tags_json = list(value or [])
                text_changed = True
            elif key == "structured_data":
                row.structured_data = dict(value or {})
                text_changed = True
            elif key == "metadata":
                row.metadata_json = dict(value or {})
        if text_changed:
            row.search_text = _search_text(
                row.content,
                row.summary or "",
                list(row.tags_json or []),
                dict(row.structured_data or {}),
            )
        row.updated_at = datetime.now(UTC)
        await self.db.flush()
        return _row_to_record(row)

    async def delete_memory(
        self, memory_id: str, *, owner_id: str | None = None
    ) -> bool:
        memory_uuid = _as_uuid(memory_id)
        if memory_uuid is None:
            return False
        conditions: list[Any] = [MemoryRow.id == memory_uuid]
        owner_condition = self._writable_owner_filter(MemoryRow.owner_id, owner_id)
        if owner_condition is not None:
            conditions.append(owner_condition)
        existing = (
            await self.db.execute(select(MemoryRow.id).where(*conditions))
        ).scalar_one_or_none()
        if existing is None:
            return False
        await self.db.execute(
            delete(MemoryAccessLogRow).where(MemoryAccessLogRow.memory_id == memory_uuid)
        )
        await self.db.execute(
            delete(MemoryRelationshipRow).where(
                or_(
                    MemoryRelationshipRow.source_memory_id == memory_uuid,
                    MemoryRelationshipRow.target_memory_id == memory_uuid,
                )
            )
        )
        await self.db.execute(
            delete(MemorySourceRow).where(MemorySourceRow.memory_id == memory_uuid)
        )
        await self.db.execute(
            delete(MemoryEmbeddingRow).where(MemoryEmbeddingRow.memory_id == memory_uuid)
        )
        await self.db.execute(delete(MemoryRow).where(MemoryRow.id == memory_uuid))
        await self.db.flush()
        return True

    async def list_memories(
        self,
        *,
        owner_id: str | None = None,
        memory_type: str | None = None,
        project_id: str | None = None,
        project_ids: list[str | None] | None = None,
        scope: str | None = None,
        statuses: list[str] | None = None,
        tags: list[str] | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> list[MemoryRecord]:
        conditions: list[Any] = []
        owner_condition = self._owner_filter(MemoryRow.owner_id, owner_id)
        if owner_condition is not None:
            conditions.append(owner_condition)
        if memory_type:
            conditions.append(MemoryRow.memory_type == memory_type)
        if project_id is not None:
            conditions.append(MemoryRow.project_id == project_id)
        if project_ids is not None:
            project_conditions: list[Any] = []
            for item in project_ids:
                if item is None:
                    project_conditions.append(MemoryRow.project_id.is_(None))
                else:
                    project_conditions.append(MemoryRow.project_id == item)
            if project_conditions:
                conditions.append(or_(*project_conditions))
            else:
                return []
        if scope:
            conditions.append(MemoryRow.scope == scope)
        if statuses:
            conditions.append(MemoryRow.status.in_(list(statuses)))
        stmt = (
            select(MemoryRow)
            .where(*conditions)
            .order_by(MemoryRow.updated_at.desc(), MemoryRow.created_at.desc())
        )
        rows = (await self.db.execute(stmt)).scalars().all()
        required_tags = set(tags or [])
        filtered: list[MemoryRecord] = []
        for row in rows:
            if required_tags and not required_tags.issubset(set(row.tags_json or [])):
                continue
            filtered.append(_row_to_record(row))
        return filtered[offset : offset + limit]

    async def add_source(self, source: MemorySource) -> MemorySource:
        now = datetime.now(UTC)
        row = MemorySourceRow(
            id=_new_uuid(source.id),
            owner_id=_as_uuid(source.owner_id),
            memory_id=_new_uuid(source.memory_id),
            source_type=source.source_type,
            source_id=source.source_id,
            title=source.title or "",
            excerpt=source.excerpt or "",
            occurred_at=_utc(source.occurred_at),
            metadata_json=dict(source.metadata or {}),
            status="active",
            scope="memory",
            created_at=_utc(source.created_at) or now,
            updated_at=_utc(source.created_at) or now,
        )
        self.db.add(row)
        await self.db.flush()
        return _row_to_source(row)

    async def list_sources(self, memory_id: str) -> list[MemorySource]:
        memory_uuid = _as_uuid(memory_id)
        if memory_uuid is None:
            return []
        stmt = (
            select(MemorySourceRow)
            .where(MemorySourceRow.memory_id == memory_uuid)
            .order_by(MemorySourceRow.created_at.asc())
        )
        rows = (await self.db.execute(stmt)).scalars().all()
        return [_row_to_source(row) for row in rows]

    async def add_relationship(
        self, relationship: MemoryRelationshipRecord
    ) -> MemoryRelationshipRecord:
        now = datetime.now(UTC)
        row = MemoryRelationshipRow(
            id=_new_uuid(relationship.id),
            owner_id=_as_uuid(relationship.owner_id),
            source_memory_id=_new_uuid(relationship.source_memory_id),
            target_memory_id=_new_uuid(relationship.target_memory_id),
            relationship_type=relationship.relationship_type,
            confidence=relationship.confidence,
            rationale=relationship.rationale or "",
            metadata_json=dict(relationship.metadata or {}),
            status=relationship.status or "active",
            scope="memory",
            created_at=_utc(relationship.created_at) or now,
            updated_at=_utc(relationship.created_at) or now,
        )
        self.db.add(row)
        await self.db.flush()
        return _row_to_relationship(row)

    async def list_relationships(self, memory_id: str) -> list[MemoryRelationshipRecord]:
        memory_uuid = _as_uuid(memory_id)
        if memory_uuid is None:
            return []
        stmt = (
            select(MemoryRelationshipRow)
            .where(
                or_(
                    MemoryRelationshipRow.source_memory_id == memory_uuid,
                    MemoryRelationshipRow.target_memory_id == memory_uuid,
                )
            )
            .order_by(MemoryRelationshipRow.created_at.asc())
        )
        rows = (await self.db.execute(stmt)).scalars().all()
        return [_row_to_relationship(row) for row in rows]

    async def get_relationship(
        self, relationship_id: str, *, owner_id: str | None = None
    ) -> MemoryRelationshipRecord | None:
        relationship_uuid = _as_uuid(relationship_id)
        if relationship_uuid is None:
            return None
        conditions: list[Any] = [MemoryRelationshipRow.id == relationship_uuid]
        owner_condition = self._owner_filter(MemoryRelationshipRow.owner_id, owner_id)
        if owner_condition is not None:
            conditions.append(owner_condition)
        row = (
            await self.db.execute(select(MemoryRelationshipRow).where(*conditions))
        ).scalar_one_or_none()
        return _row_to_relationship(row) if row is not None else None

    async def update_relationship(
        self,
        relationship_id: str,
        updates: dict[str, Any],
        *,
        owner_id: str | None = None,
    ) -> MemoryRelationshipRecord | None:
        relationship_uuid = _as_uuid(relationship_id)
        if relationship_uuid is None:
            return None
        conditions: list[Any] = [MemoryRelationshipRow.id == relationship_uuid]
        owner_condition = self._writable_owner_filter(
            MemoryRelationshipRow.owner_id, owner_id
        )
        if owner_condition is not None:
            conditions.append(owner_condition)
        row = (
            await self.db.execute(select(MemoryRelationshipRow).where(*conditions))
        ).scalar_one_or_none()
        if row is None:
            return None
        mapping = {
            "relationship_type": "relationship_type",
            "confidence": "confidence",
            "rationale": "rationale",
            "status": "status",
            "source_memory_id": "source_memory_id",
            "target_memory_id": "target_memory_id",
        }
        for key, value in updates.items():
            if key == "metadata":
                row.metadata_json = dict(value or {})
            elif key in mapping:
                if key in ("source_memory_id", "target_memory_id"):
                    value = _as_uuid(value) or getattr(row, mapping[key])
                setattr(row, mapping[key], value)
        row.updated_at = datetime.now(UTC)
        await self.db.flush()
        return _row_to_relationship(row)

    async def upsert_embedding(
        self,
        memory_id: str,
        embedding: list[float],
        *,
        model: str,
        dimensions: int,
        owner_id: str | None = None,
    ) -> None:
        memory_uuid = _as_uuid(memory_id)
        if memory_uuid is None:
            return
        stmt = select(MemoryEmbeddingRow).where(
            MemoryEmbeddingRow.memory_id == memory_uuid,
            MemoryEmbeddingRow.model == model,
        )
        row = (await self.db.execute(stmt)).scalar_one_or_none()
        vector = [float(value) for value in embedding]
        if row is None:
            row = MemoryEmbeddingRow(
                id=uuid.uuid4(),
                owner_id=_as_uuid(owner_id),
                memory_id=memory_uuid,
                model=model,
                dimensions=dimensions,
                embedding_json=vector,
                status="active",
                scope="memory",
            )
            self.db.add(row)
        else:
            row.embedding_json = vector
            row.dimensions = dimensions
            row.updated_at = datetime.now(UTC)
        await self.db.flush()
        if self._dialect() == "postgresql":
            try:
                await self.db.execute(
                    text(
                        "UPDATE memory_embeddings "
                        "SET embedding_vector = CAST(:vector AS vector) "
                        "WHERE id = :row_id"
                    ),
                    {
                        "vector": format_pgvector_literal(vector),
                        "row_id": row.id,
                    },
                )
            except SQLAlchemyError:
                # A database provisioned before pgvector was enabled still works
                # through the portable JSON embedding representation.
                pass

    async def get_embeddings(
        self,
        memory_ids: list[str],
        *,
        model: str | None = None,
    ) -> dict[str, list[float]]:
        parsed = [
            parsed_uuid
            for item in memory_ids
            if (parsed_uuid := _as_uuid(item)) is not None
        ]
        if not parsed:
            return {}
        stmt = select(MemoryEmbeddingRow).where(
            MemoryEmbeddingRow.memory_id.in_(parsed)
        )
        if model is not None:
            stmt = stmt.where(MemoryEmbeddingRow.model == model)
        rows = (await self.db.execute(stmt)).scalars().all()
        result: dict[str, list[float]] = {}
        for row in rows:
            result[str(row.memory_id)] = [
                float(value) for value in (row.embedding_json or [])
            ]
        return result

    async def log_access(self, event: MemoryAccessEvent) -> None:
        memory_uuid = _as_uuid(event.memory_id)
        if memory_uuid is None:
            return
        now = datetime.now(UTC)
        row = MemoryAccessLogRow(
            id=_new_uuid(event.id),
            owner_id=_as_uuid(event.owner_id),
            memory_id=memory_uuid,
            access_type=event.access_type,
            query=event.query or "",
            score=event.score,
            context_json=dict(event.context or {}),
            accessed_at=_utc(event.accessed_at) or now,
            status="logged",
            scope="memory",
            created_at=now,
            updated_at=now,
        )
        self.db.add(row)
        await self.db.flush()

    async def list_access_logs(
        self, memory_id: str, *, limit: int = 50
    ) -> list[MemoryAccessEvent]:
        memory_uuid = _as_uuid(memory_id)
        if memory_uuid is None:
            return []
        stmt = (
            select(MemoryAccessLogRow)
            .where(MemoryAccessLogRow.memory_id == memory_uuid)
            .order_by(MemoryAccessLogRow.accessed_at.desc())
            .limit(max(1, limit))
        )
        rows = list((await self.db.execute(stmt)).scalars().all())
        rows.reverse()
        return [_row_to_access_event(row) for row in rows]

    async def _get_user(self, owner_id: str | None) -> User | None:
        owner_uuid = _as_uuid(owner_id)
        if owner_uuid is None:
            return None
        return (
            await self.db.execute(select(User).where(User.id == owner_uuid))
        ).scalar_one_or_none()

    async def get_memory_settings(self, owner_id: str | None) -> dict[str, Any]:
        user = await self._get_user(owner_id)
        if user is None:
            return {}
        preferences = user.preferences if isinstance(user.preferences, dict) else {}
        settings = preferences.get("memory")
        return dict(settings) if isinstance(settings, dict) else {}

    async def save_memory_settings(
        self, owner_id: str | None, settings: dict[str, Any]
    ) -> dict[str, Any]:
        user = await self._get_user(owner_id)
        if user is None:
            return dict(settings)
        preferences = dict(user.preferences) if isinstance(user.preferences, dict) else {}
        preferences["memory"] = dict(settings)
        user.preferences = preferences
        await self.db.flush()
        return dict(settings)
