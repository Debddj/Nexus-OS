"""Memory persistence protocol and an in-memory implementation for tests."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import uuid4

from .models import (
    MemoryAccessEvent,
    MemoryRecord,
    MemoryRelationshipRecord,
    MemorySource,
)


class MemoryRepository(Protocol):
    """Persistence contract consumed by the Memory Manager."""

    async def create_memory(self, record: MemoryRecord) -> MemoryRecord:  # pragma: no cover
        ...

    async def get_memory(
        self, memory_id: str, *, owner_id: str | None = None
    ) -> MemoryRecord | None:  # pragma: no cover
        ...

    async def update_memory(
        self,
        memory_id: str,
        updates: dict[str, Any],
        *,
        owner_id: str | None = None,
    ) -> MemoryRecord | None:  # pragma: no cover
        ...

    async def delete_memory(
        self, memory_id: str, *, owner_id: str | None = None
    ) -> bool:  # pragma: no cover
        ...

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
    ) -> list[MemoryRecord]:  # pragma: no cover
        ...

    async def add_source(self, source: MemorySource) -> MemorySource:  # pragma: no cover
        ...

    async def list_sources(self, memory_id: str) -> list[MemorySource]:  # pragma: no cover
        ...

    async def add_relationship(
        self, relationship: MemoryRelationshipRecord
    ) -> MemoryRelationshipRecord:  # pragma: no cover
        ...

    async def list_relationships(
        self, memory_id: str
    ) -> list[MemoryRelationshipRecord]:  # pragma: no cover
        ...

    async def get_relationship(
        self, relationship_id: str, *, owner_id: str | None = None
    ) -> MemoryRelationshipRecord | None:  # pragma: no cover
        ...

    async def update_relationship(
        self,
        relationship_id: str,
        updates: dict[str, Any],
        *,
        owner_id: str | None = None,
    ) -> MemoryRelationshipRecord | None:  # pragma: no cover
        ...

    async def upsert_embedding(
        self,
        memory_id: str,
        embedding: list[float],
        *,
        model: str,
        dimensions: int,
        owner_id: str | None = None,
    ) -> None:  # pragma: no cover
        ...

    async def get_embeddings(
        self,
        memory_ids: list[str],
        *,
        model: str | None = None,
    ) -> dict[str, list[float]]:  # pragma: no cover
        ...

    async def log_access(self, event: MemoryAccessEvent) -> None:  # pragma: no cover
        ...

    async def list_access_logs(
        self, memory_id: str, *, limit: int = 50
    ) -> list[MemoryAccessEvent]:  # pragma: no cover
        ...

    async def get_memory_settings(self, owner_id: str | None) -> dict[str, Any]:  # pragma: no cover
        ...

    async def save_memory_settings(
        self, owner_id: str | None, settings: dict[str, Any]
    ) -> dict[str, Any]:  # pragma: no cover
        ...


def _owned(record_owner: str | None, owner_id: str | None) -> bool:
    if owner_id is None:
        return True
    return record_owner in (owner_id, None)


class InMemoryMemoryRepository:
    """In-memory repository used for package tests and lightweight contexts."""

    def __init__(self) -> None:
        self.memories: dict[str, MemoryRecord] = {}
        self.sources: dict[str, MemorySource] = {}
        self.relationships: dict[str, MemoryRelationshipRecord] = {}
        self.embeddings: dict[str, tuple[str, list[float]]] = {}
        self.access_logs: list[MemoryAccessEvent] = []
        self.settings: dict[str, dict[str, Any]] = {}

    async def create_memory(self, record: MemoryRecord) -> MemoryRecord:
        now = datetime.now(UTC)
        stored = replace(
            record,
            id=record.id or str(uuid4()),
            created_at=record.created_at or now,
            updated_at=record.updated_at or now,
        )
        self.memories[stored.id] = stored
        return replace(stored)

    async def get_memory(
        self, memory_id: str, *, owner_id: str | None = None
    ) -> MemoryRecord | None:
        record = self.memories.get(memory_id)
        if record is None or not _owned(record.owner_id, owner_id):
            return None
        return replace(record)

    async def update_memory(
        self,
        memory_id: str,
        updates: dict[str, Any],
        *,
        owner_id: str | None = None,
    ) -> MemoryRecord | None:
        record = self.memories.get(memory_id)
        if record is None or not _owned(record.owner_id, owner_id):
            return None
        allowed = {
            "content",
            "memory_type",
            "summary",
            "structured_data",
            "source_type",
            "source_id",
            "project_id",
            "scope",
            "tags",
            "importance",
            "confidence",
            "status",
            "approval_status",
            "expiration_at",
            "last_accessed_at",
            "access_count",
            "metadata",
        }
        payload = {key: value for key, value in updates.items() if key in allowed}
        payload["updated_at"] = datetime.now(UTC)
        updated = replace(record, **payload)
        self.memories[memory_id] = updated
        return replace(updated)

    async def delete_memory(self, memory_id: str, *, owner_id: str | None = None) -> bool:
        record = self.memories.get(memory_id)
        if record is None or not _owned(record.owner_id, owner_id):
            return False
        del self.memories[memory_id]
        self.embeddings.pop(memory_id, None)
        for source_id in [
            key for key, source in self.sources.items() if source.memory_id == memory_id
        ]:
            self.sources.pop(source_id, None)
        for rel_id in [
            key
            for key, rel in self.relationships.items()
            if rel.source_memory_id == memory_id or rel.target_memory_id == memory_id
        ]:
            self.relationships.pop(rel_id, None)
        self.access_logs = [
            event for event in self.access_logs if event.memory_id != memory_id
        ]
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
        rows = list(self.memories.values())
        results: list[MemoryRecord] = []
        for record in rows:
            if not _owned(record.owner_id, owner_id):
                continue
            if memory_type and record.memory_type != memory_type:
                continue
            if project_id is not None and record.project_id != project_id:
                continue
            if project_ids is not None and record.project_id not in project_ids:
                continue
            if scope and record.scope != scope:
                continue
            if statuses and record.status not in statuses:
                continue
            if tags and not set(tags).issubset(set(record.tags)):
                continue
            results.append(replace(record))
        results.sort(key=lambda item: item.updated_at or datetime.min.replace(tzinfo=UTC), reverse=True)
        return results[offset : offset + limit]

    async def add_source(self, source: MemorySource) -> MemorySource:
        stored = replace(
            source,
            id=source.id or str(uuid4()),
            created_at=source.created_at or datetime.now(UTC),
        )
        self.sources[stored.id] = stored
        return replace(stored)

    async def list_sources(self, memory_id: str) -> list[MemorySource]:
        rows = [replace(source) for source in self.sources.values() if source.memory_id == memory_id]
        rows.sort(key=lambda item: item.created_at or datetime.min.replace(tzinfo=UTC))
        return rows

    async def add_relationship(
        self, relationship: MemoryRelationshipRecord
    ) -> MemoryRelationshipRecord:
        stored = replace(
            relationship,
            id=relationship.id or str(uuid4()),
            created_at=relationship.created_at or datetime.now(UTC),
        )
        self.relationships[stored.id] = stored
        return replace(stored)

    async def list_relationships(self, memory_id: str) -> list[MemoryRelationshipRecord]:
        return [
            replace(rel)
            for rel in self.relationships.values()
            if rel.source_memory_id == memory_id or rel.target_memory_id == memory_id
        ]

    async def get_relationship(
        self, relationship_id: str, *, owner_id: str | None = None
    ) -> MemoryRelationshipRecord | None:
        relationship = self.relationships.get(relationship_id)
        if relationship is None or not _owned(relationship.owner_id, owner_id):
            return None
        return replace(relationship)

    async def update_relationship(
        self,
        relationship_id: str,
        updates: dict[str, Any],
        *,
        owner_id: str | None = None,
    ) -> MemoryRelationshipRecord | None:
        relationship = self.relationships.get(relationship_id)
        if relationship is None or not _owned(relationship.owner_id, owner_id):
            return None
        allowed = {
            "relationship_type",
            "confidence",
            "rationale",
            "metadata",
            "status",
            "source_memory_id",
            "target_memory_id",
        }
        payload = {key: value for key, value in updates.items() if key in allowed}
        updated = replace(relationship, **payload)
        self.relationships[relationship_id] = updated
        return replace(updated)

    async def upsert_embedding(
        self,
        memory_id: str,
        embedding: list[float],
        *,
        model: str,
        dimensions: int,
        owner_id: str | None = None,
    ) -> None:
        self.embeddings[memory_id] = (model, [float(value) for value in embedding])

    async def get_embeddings(
        self,
        memory_ids: list[str],
        *,
        model: str | None = None,
    ) -> dict[str, list[float]]:
        result: dict[str, list[float]] = {}
        for memory_id in memory_ids:
            entry = self.embeddings.get(memory_id)
            if entry is None:
                continue
            stored_model, vector = entry
            if model is not None and stored_model != model:
                continue
            result[memory_id] = list(vector)
        return result

    async def log_access(self, event: MemoryAccessEvent) -> None:
        stored = replace(
            event,
            id=event.id or str(uuid4()),
            accessed_at=event.accessed_at or datetime.now(UTC),
        )
        self.access_logs.append(stored)

    async def list_access_logs(
        self, memory_id: str, *, limit: int = 50
    ) -> list[MemoryAccessEvent]:
        rows = [event for event in self.access_logs if event.memory_id == memory_id]
        return rows[-limit:]

    async def get_memory_settings(self, owner_id: str | None) -> dict[str, Any]:
        if owner_id is None:
            return {}
        return dict(self.settings.get(owner_id, {}))

    async def save_memory_settings(
        self, owner_id: str | None, settings: dict[str, Any]
    ) -> dict[str, Any]:
        if owner_id is None:
            return dict(settings)
        self.settings[owner_id] = dict(settings)
        return dict(settings)
