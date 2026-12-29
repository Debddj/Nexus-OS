"""API-facing memory service for Phase 7 personalised memory.

The service bridges the HTTP/API layer, chat/task integration hooks, and the
agent-independent :class:`packages.memory.MemoryManager`. It keeps owner scoping
and event emission in one place so routers and background services share the
same behaviour.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from packages.memory import (
    MemoryManager,
    MemoryRecord,
    MemorySearchHit,
    MemorySearchQuery,
    MemorySettings,
)

try:
    from database.models import Project, User
    from services.events import event_bus
    from services.memory_repository import SQLAlchemyMemoryRepository
except ImportError:  # pragma: no cover
    from apps.api.database.models import Project, User
    from apps.api.services.events import event_bus
    from apps.api.services.memory_repository import SQLAlchemyMemoryRepository

logger = logging.getLogger(__name__)


class MemoryValidationError(ValueError):
    """Raised when a memory request violates Phase 7 domain rules."""


def get_memory_manager(db: AsyncSession) -> MemoryManager:
    """Return a MemoryManager bound to the request's async SQLAlchemy session."""
    return MemoryManager(SQLAlchemyMemoryRepository(db))


def serialize_memory(record: MemoryRecord) -> dict[str, Any]:
    """Serialize a memory record for API responses (compatible with legacy fields)."""
    data = record.to_dict(iso=True)
    # Legacy clients expect ``created_at`` / ``updated_at`` as ISO strings.
    # ``to_dict(iso=True)`` already provides them along with ``type`` and
    # ``memory_type`` aliases.
    data["sources_count"] = int((record.structured_data or {}).get("sources_count", 0))
    return data


def serialize_hit(hit: MemorySearchHit) -> dict[str, Any]:
    """Serialize a ranked retrieval hit including semantic/keyword breakdown."""
    data = hit.to_dict(iso=True)
    data["sources_count"] = int((hit.record.structured_data or {}).get("sources_count", 0))
    return data


def _serialize_ingest_result(result: Mapping[str, Any]) -> dict[str, Any]:
    converted: dict[str, Any] = {}
    for key, value in result.items():
        if key in ("created", "approved", "pending"):
            converted[key] = [
                serialize_memory(item) if isinstance(item, MemoryRecord) else item
                for item in (value or [])
            ]
        else:
            converted[key] = value
    return converted


async def _emit_memory_events(result: Mapping[str, Any]) -> None:
    for record in result.get("created", []) or []:
        if not isinstance(record, MemoryRecord):
            continue
        await event_bus.emit(
            "memory.created",
            payload={
                "memory_id": record.id,
                "type": record.memory_type,
                "scope": record.scope,
                "project_id": record.project_id,
                "status": record.status,
            },
        )
    for record in result.get("pending", []) or []:
        if not isinstance(record, MemoryRecord):
            continue
        await event_bus.emit(
            "memory.pending_approval",
            payload={
                "memory_id": record.id,
                "type": record.memory_type,
                "importance": record.importance,
                "source_type": record.source_type,
            },
        )


def _record_for_response(
    record: MemoryRecord, result: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    payload = serialize_memory(record)
    if result is not None:
        payload["contradictions"] = list(result.get("contradictions") or [])
        payload["duplicates"] = list(result.get("duplicates") or [])
    return payload


# ---------------------------------------------------------------------------
# Conversation / task / project extraction
# ---------------------------------------------------------------------------
async def extract_conversation_memories(
    db: AsyncSession,
    *,
    owner_id: str,
    conversation_id: str | None,
    messages: Sequence[Mapping[str, Any] | tuple[str, str] | str],
    project_id: str | None = None,
    max_items: int | None = None,
) -> dict[str, Any]:
    """Extract and persist memories from a finished conversation turn."""
    manager = get_memory_manager(db)
    try:
        async with db.begin_nested():
            result = await manager.ingest_conversation(
                messages,
                owner_id=owner_id,
                conversation_id=conversation_id,
                project_id=project_id,
                max_items=max_items,
            )
    except Exception:  # pragma: no cover - defensive boundary around hooks
        logger.exception("Conversation memory extraction failed")
        return {"created": [], "approved": [], "pending": [], "duplicates": [], "skipped": [], "contradictions": []}
    await _emit_memory_events(result)
    return _serialize_ingest_result(result)


async def extract_task_memories(
    db: AsyncSession,
    *,
    owner_id: str,
    task: Mapping[str, Any],
    project_id: str | None = None,
    verified: bool | None = None,
) -> dict[str, Any]:
    """Extract and persist memories from a completed or failed task."""
    manager = get_memory_manager(db)
    try:
        async with db.begin_nested():
            result = await manager.ingest_task(
                task,
                owner_id=owner_id,
                project_id=project_id,
                verified=verified,
            )
    except Exception:  # pragma: no cover - defensive boundary around hooks
        logger.exception("Task memory extraction failed")
        return {"created": [], "approved": [], "pending": [], "duplicates": [], "skipped": [], "contradictions": []}
    await _emit_memory_events(result)
    return _serialize_ingest_result(result)


async def ingest_project_knowledge(
    db: AsyncSession,
    *,
    owner_id: str,
    project_id: str,
    knowledge: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Ingest project knowledge facets as project-scoped memories."""
    manager = get_memory_manager(db)
    payload: Mapping[str, Any]
    if knowledge is not None:
        payload = knowledge
    else:
        payload = _load_project_knowledge_snapshot(project_id)
    result = await manager.ingest_project_knowledge(
        payload,
        project_id=str(project_id),
        owner_id=owner_id,
        source_id=str(project_id),
    )
    await _emit_memory_events(result)
    return _serialize_ingest_result(result)


def _load_project_knowledge_snapshot(project_id: str) -> dict[str, Any]:
    """Load a persisted Project Knowledge Index snapshot when available."""
    try:
        from apps.worker.workflows.project_knowledge import ProjectKnowledgeIndex
    except ImportError as exc:  # pragma: no cover - worker package always present
        raise MemoryValidationError("Project knowledge index is unavailable") from exc
    try:
        snapshot = ProjectKnowledgeIndex().load(str(project_id))
    except KeyError as exc:
        raise MemoryValidationError(
            "No stored project knowledge snapshot was found; pass a knowledge payload or build the index first"
        ) from exc
    return snapshot.model_dump(mode="json")


async def build_chat_memory_context(
    db: AsyncSession,
    *,
    owner_id: str,
    query: str,
    project_id: str | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Retrieve compact memory context for a chat prompt."""
    if not (query or "").strip():
        return []
    manager = get_memory_manager(db)
    try:
        return await manager.retrieve_context(
            query,
            owner_id=owner_id,
            project_id=project_id,
            limit=limit,
            record_access=False,
        )
    except Exception:  # pragma: no cover - memory must not break chat
        logger.exception("Memory retrieval for chat context failed")
        return []


def format_memory_context(memories: Sequence[Mapping[str, Any]]) -> str:
    """Render retrieved memories into a compact system-prompt block."""
    if not memories:
        return ""
    lines = ["Relevant remembered context (use only when helpful):"]
    for item in memories:
        content = str(item.get("content") or "").strip()
        if not content:
            continue
        memory_type = item.get("type") or "semantic"
        project = item.get("project_id")
        suffix = f" [project: {project}]" if project else ""
        lines.append(f"- ({memory_type}{suffix}) {content}")
    return "\n".join(lines) if len(lines) > 1 else ""


async def retrieve_memory_context(
    db: AsyncSession,
    *,
    owner_id: str,
    query: str,
    project_id: str | None = None,
    limit: int = 5,
    record_access: bool = False,
) -> list[dict[str, Any]]:
    """Retrieve compact memory context for orchestration and other consumers."""
    manager = get_memory_manager(db)
    return await manager.retrieve_context(
        query,
        owner_id=owner_id,
        project_id=project_id,
        limit=limit,
        record_access=record_access,
    )


# ---------------------------------------------------------------------------
# CRUD / search / maintenance
# ---------------------------------------------------------------------------
async def list_memories(
    db: AsyncSession,
    *,
    owner_id: str,
    memory_type: str | None = None,
    project_id: str | None = None,
    scope: str | None = None,
    statuses: list[str] | None = None,
    tags: list[str] | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    manager = get_memory_manager(db)
    records = await manager.list_memories(
        owner_id=owner_id,
        memory_type=memory_type,
        project_id=project_id,
        scope=scope,
        statuses=statuses,
        tags=tags,
        limit=limit,
        offset=offset,
    )
    return [serialize_memory(record) for record in records]


async def get_memory(
    db: AsyncSession,
    *,
    owner_id: str,
    memory_id: str,
    include_relations: bool = False,
) -> dict[str, Any] | None:
    manager = get_memory_manager(db)
    record = await manager.get_memory(memory_id, owner_id=owner_id)
    if record is None:
        return None
    payload = serialize_memory(record)
    if include_relations:
        payload["sources"] = [
            source.to_dict(iso=True) for source in await manager.get_sources(memory_id)
        ]
        payload["relationships"] = [
            rel.to_dict(iso=True) for rel in await manager.get_relationships(memory_id)
        ]
        payload["access_logs"] = [
            event.to_dict(iso=True) for event in await manager.get_access_logs(memory_id, limit=50)
        ]
    return payload


async def create_memory(
    db: AsyncSession,
    *,
    owner_id: str,
    content: str,
    memory_type: str | None = None,
    tags: list[str] | None = None,
    project_id: str | None = None,
    scope: str | None = None,
    source_type: str = "user",
    source_id: str | None = None,
    importance: float | None = None,
    confidence: float | None = None,
    summary: str = "",
    structured_data: Mapping[str, Any] | None = None,
    metadata: Mapping[str, Any] | None = None,
    expiration_at: datetime | str | None = None,
    title: str = "",
    excerpt: str = "",
) -> dict[str, Any]:
    manager = get_memory_manager(db)
    try:
        record = await manager.create_memory(
            content=content,
            memory_type=memory_type,
            tags=tags,
            project_id=project_id,
            scope=scope,
            source_type=source_type,
            source_id=source_id,
            importance=importance,
            confidence=confidence,
            summary=summary,
            structured_data=structured_data,
            metadata=metadata,
            expiration_at=expiration_at,
            owner_id=owner_id,
            approval_status="approved",
            status="active",
            title=title,
            excerpt=excerpt,
            reason="explicit",
        )
    except ValueError as exc:
        raise MemoryValidationError(str(exc)) from exc

    contradictions: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []
    settings = await manager.get_settings(owner_id)
    if settings.consolidation_enabled:
        report = await manager.consolidate(owner_id=owner_id, apply=True, settings=settings)
        contradictions = list(report.contradictions)
        duplicates = [
            item for item in report.duplicates_found if record.id in item.get("duplicate_ids", [])
        ]
        if record.id in report.merged_ids:
            merged_into = (record.metadata or {}).get("merged_into")
            refreshed = (
                await manager.get_memory(str(merged_into), owner_id=owner_id)
                if merged_into
                else None
            )
            if refreshed is not None:
                record = refreshed
    record = await manager.get_memory(record.id, owner_id=owner_id) or record
    await event_bus.emit(
        "memory.created",
        payload={
            "memory_id": record.id,
            "type": record.memory_type,
            "scope": record.scope,
            "project_id": record.project_id,
            "status": record.status,
        },
    )
    payload = serialize_memory(record)
    payload["contradictions"] = contradictions
    payload["duplicates"] = duplicates
    return payload


async def update_memory(
    db: AsyncSession,
    *,
    owner_id: str,
    memory_id: str,
    updates: Mapping[str, Any],
) -> dict[str, Any] | None:
    manager = get_memory_manager(db)
    try:
        updated = await manager.update_memory(memory_id, updates, owner_id=owner_id)
    except ValueError as exc:
        raise MemoryValidationError(str(exc)) from exc
    if updated is None:
        return None
    await event_bus.emit(
        "memory.updated",
        payload={
            "memory_id": updated.id,
            "type": updated.memory_type,
            "status": updated.status,
        },
    )
    return serialize_memory(updated)


async def delete_memory(
    db: AsyncSession, *, owner_id: str, memory_id: str
) -> bool:
    manager = get_memory_manager(db)
    deleted = await manager.delete_memory(memory_id, owner_id=owner_id)
    if deleted:
        await event_bus.emit("memory.deleted", payload={"memory_id": memory_id})
    return deleted


async def search_memories(
    db: AsyncSession,
    *,
    owner_id: str,
    query: str = "",
    memory_type: str | None = None,
    project_id: str | None = None,
    scope: str | None = None,
    tags: list[str] | None = None,
    statuses: list[str] | None = None,
    limit: int = 10,
    offset: int = 0,
    min_score: float | None = None,
    include_pending: bool = False,
    record_access: bool | None = None,
) -> list[dict[str, Any]]:
    manager = get_memory_manager(db)
    search_query = MemorySearchQuery(
        query=query or "",
        memory_type=memory_type,
        project_id=project_id,
        scope=scope,
        tags=list(tags or []),
        statuses=statuses,
        limit=limit,
        offset=offset,
        min_score=min_score,
        include_pending=include_pending,
        record_access=record_access,
    )
    hits = await manager.search(search_query, owner_id=owner_id)
    return [serialize_hit(hit) for hit in hits]


async def get_graph(db: AsyncSession, *, owner_id: str) -> dict[str, Any]:
    manager = get_memory_manager(db)
    records = await manager.list_memories(owner_id=owner_id, statuses=None, limit=500)
    nodes = [
        {
            "id": record.id,
            "label": record.summary or record.content[:80],
            "type": record.memory_type,
            "content": record.content,
            "project_id": record.project_id,
            "scope": record.scope,
            "status": record.status,
            "importance": record.importance,
        }
        for record in records
    ]
    edges: list[dict[str, Any]] = []
    seen_relationships: set[str] = set()
    for record in records:
        for relationship in await manager.get_relationships(record.id):
            if relationship.id in seen_relationships:
                continue
            seen_relationships.add(relationship.id)
            edges.append(
                {
                    "id": relationship.id,
                    "source": relationship.source_memory_id,
                    "target": relationship.target_memory_id,
                    "relationship": relationship.relationship_type,
                    "type": relationship.relationship_type,
                    "weight": relationship.confidence,
                    "status": relationship.status,
                    "rationale": relationship.rationale,
                }
            )
    return {"nodes": nodes, "edges": edges}


async def list_pending_memories(db: AsyncSession, *, owner_id: str) -> list[dict[str, Any]]:
    manager = get_memory_manager(db)
    records = await manager.list_pending(owner_id=owner_id)
    return [serialize_memory(record) for record in records]


async def approve_memory(
    db: AsyncSession, *, owner_id: str, memory_id: str
) -> dict[str, Any] | None:
    manager = get_memory_manager(db)
    existing = await manager.get_memory(memory_id, owner_id=owner_id)
    if existing is None:
        return None
    updated = await manager.approve_memory(memory_id, owner_id=owner_id)
    if updated is None:
        return None
    await event_bus.emit(
        "memory.approved",
        payload={"memory_id": updated.id, "type": updated.memory_type},
    )
    return serialize_memory(updated)


async def reject_memory(
    db: AsyncSession, *, owner_id: str, memory_id: str
) -> dict[str, Any] | None:
    manager = get_memory_manager(db)
    existing = await manager.get_memory(memory_id, owner_id=owner_id)
    if existing is None:
        return None
    updated = await manager.reject_memory(memory_id, owner_id=owner_id)
    if updated is None:
        return None
    await event_bus.emit(
        "memory.rejected",
        payload={"memory_id": updated.id, "type": updated.memory_type},
    )
    return serialize_memory(updated)


async def get_memory_sources(
    db: AsyncSession, *, owner_id: str, memory_id: str
) -> list[dict[str, Any]] | None:
    manager = get_memory_manager(db)
    if await manager.get_memory(memory_id, owner_id=owner_id) is None:
        return None
    return [source.to_dict(iso=True) for source in await manager.get_sources(memory_id)]


async def get_memory_relationships(
    db: AsyncSession, *, owner_id: str, memory_id: str
) -> list[dict[str, Any]] | None:
    manager = get_memory_manager(db)
    if await manager.get_memory(memory_id, owner_id=owner_id) is None:
        return None
    return [rel.to_dict(iso=True) for rel in await manager.get_relationships(memory_id)]


async def get_memory_access_logs(
    db: AsyncSession, *, owner_id: str, memory_id: str, limit: int = 50
) -> list[dict[str, Any]] | None:
    manager = get_memory_manager(db)
    if await manager.get_memory(memory_id, owner_id=owner_id) is None:
        return None
    events = await manager.get_access_logs(memory_id, limit=limit)
    return [event.to_dict(iso=True) for event in events]


async def get_settings(db: AsyncSession, *, owner_id: str) -> MemorySettings:
    return await get_memory_manager(db).get_settings(owner_id)


async def update_settings(
    db: AsyncSession, *, owner_id: str, updates: Mapping[str, Any]
) -> MemorySettings:
    return await get_memory_manager(db).update_settings(updates, owner_id=owner_id)


async def consolidate_memories(
    db: AsyncSession, *, owner_id: str, apply: bool = True
) -> dict[str, Any]:
    report = await get_memory_manager(db).consolidate(owner_id=owner_id, apply=apply)
    return report.to_dict()


async def list_contradictions(db: AsyncSession, *, owner_id: str) -> list[dict[str, Any]]:
    return await get_memory_manager(db).list_unresolved_contradictions(owner_id=owner_id)


async def resolve_contradiction(
    db: AsyncSession,
    *,
    owner_id: str,
    relationship_id: str,
    resolution: str,
    chosen_memory_id: str | None = None,
) -> dict[str, Any] | None:
    manager = get_memory_manager(db)
    try:
        outcome = await manager.resolve_contradiction(
            relationship_id,
            resolution,
            owner_id=owner_id,
            chosen_memory_id=chosen_memory_id,
        )
    except ValueError as exc:
        raise MemoryValidationError(str(exc)) from exc
    if outcome is None:
        return None
    relationship = outcome["relationship"]
    await event_bus.emit(
        "memory.contradiction.resolved",
        payload={
            "relationship_id": relationship.id,
            "resolution": resolution,
            "chosen_memory_id": outcome.get("chosen_memory_id"),
        },
    )
    return {
        "relationship": relationship.to_dict(iso=True) if relationship else None,
        "chosen_memory_id": outcome.get("chosen_memory_id"),
        "outdated_memory_id": outcome.get("outdated_memory_id"),
    }


async def export_memories(
    db: AsyncSession, *, owner_id: str, include_access_logs: bool = False
) -> dict[str, Any]:
    return await get_memory_manager(db).export_memories(
        owner_id=owner_id, include_access_logs=include_access_logs
    )


def validate_project_owner(project: Project | None, owner_id: str | None) -> bool:
    """Return whether a project is visible to the given owner."""
    if project is None:
        return False
    if project.owner_id is None:
        return True
    if not owner_id:
        return False
    try:
        return project.owner_id == uuid.UUID(str(owner_id))
    except ValueError:
        return str(project.owner_id) == str(owner_id)


async def get_visible_project(
    db: AsyncSession, *, owner_id: str, project_id: str
) -> Project | None:
    """Load a project visible to the owner, matching UUID or slug."""
    try:
        parsed = uuid.UUID(str(project_id))
    except ValueError:
        parsed = None
    if parsed is not None:
        project = (
            await db.execute(select(Project).where(Project.id == parsed))
        ).scalar_one_or_none()
        return project if validate_project_owner(project, owner_id) else None
    project = (
        await db.execute(select(Project).where(Project.slug == str(project_id)))
    ).scalar_one_or_none()
    return project if validate_project_owner(project, owner_id) else None


async def get_user(db: AsyncSession, owner_id: str) -> User | None:
    try:
        parsed = uuid.UUID(str(owner_id))
    except ValueError:
        return None
    return (await db.execute(select(User).where(User.id == parsed))).scalar_one_or_none()
