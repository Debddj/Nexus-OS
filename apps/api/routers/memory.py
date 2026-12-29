"""Nexus OS — Personalised Memory Router (Phase 7).

Maintains the existing Phase 1 response shapes (``/search``, create, get,
delete, ``/graph``) while exposing the Phase 7 Memory Manager capabilities:
classification, approval workflow, source inspection, hybrid retrieval,
consolidation, contradiction resolution, export, and per-user settings.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from auth.dependencies import AuthContext, get_current_auth
    from database import get_db
    from schemas.common import DeleteResponse
    from schemas.domain import (
        MemoryConsolidationRequest,
        MemoryContradictionResolveRequest,
        MemoryCreateRequest,
        MemoryProjectSyncRequest,
        MemorySearchRequest,
        MemorySettingsUpdateRequest,
        MemoryUpdateRequest,
    )
    from services import memory as memory_service
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, get_current_auth
    from apps.api.database import get_db
    from apps.api.schemas.common import DeleteResponse
    from apps.api.schemas.domain import (
        MemoryConsolidationRequest,
        MemoryContradictionResolveRequest,
        MemoryCreateRequest,
        MemoryProjectSyncRequest,
        MemorySearchRequest,
        MemorySettingsUpdateRequest,
        MemoryUpdateRequest,
    )
    from apps.api.services import memory as memory_service

router = APIRouter()


def _owner(auth: AuthContext) -> str:
    return str(auth.user.id)


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found")


def _validation_error(exc: Exception) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc))


# ---------------------------------------------------------------------------
# Static routes (declared before /{memory_id} so they are never captured)
# ---------------------------------------------------------------------------
@router.get("/graph")
async def get_knowledge_graph(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return await memory_service.get_graph(db, owner_id=_owner(auth))


@router.get("/settings")
async def get_memory_settings(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    settings = await memory_service.get_settings(db, owner_id=_owner(auth))
    return settings.to_dict()


@router.put("/settings")
async def update_memory_settings(
    request: MemorySettingsUpdateRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    payload = request.model_dump(exclude_unset=True)
    settings = await memory_service.update_settings(
        db, owner_id=_owner(auth), updates=payload
    )
    return settings.to_dict()


@router.get("/export")
async def export_memory(
    include_access_logs: bool = Query(default=False),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return await memory_service.export_memories(
        db, owner_id=_owner(auth), include_access_logs=include_access_logs
    )


@router.get("/pending")
async def list_pending_memories(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    items = await memory_service.list_pending_memories(db, owner_id=_owner(auth))
    return {"items": items, "count": len(items)}


@router.get("/contradictions")
async def list_memory_contradictions(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    items = await memory_service.list_contradictions(db, owner_id=_owner(auth))
    return {"items": items, "count": len(items)}


@router.post("/contradictions/{relationship_id}/resolve")
async def resolve_memory_contradiction(
    relationship_id: str,
    request: MemoryContradictionResolveRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    try:
        outcome = await memory_service.resolve_contradiction(
            db,
            owner_id=_owner(auth),
            relationship_id=relationship_id,
            resolution=request.resolution,
            chosen_memory_id=request.chosen_memory_id,
        )
    except memory_service.MemoryValidationError as exc:
        raise _validation_error(exc) from exc
    if outcome is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Memory contradiction not found",
        )
    return outcome


@router.post("/consolidate")
async def consolidate_memories(
    request: MemoryConsolidationRequest | None = None,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    apply = True if request is None else request.apply
    return await memory_service.consolidate_memories(
        db, owner_id=_owner(auth), apply=apply
    )


@router.post("/search")
async def search_memory(
    request: MemorySearchRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    results = await memory_service.search_memories(
        db,
        owner_id=_owner(auth),
        query=request.query,
        memory_type=request.type,
        project_id=request.project_id,
        scope=request.scope,
        tags=request.tags,
        statuses=request.statuses,
        limit=request.limit,
        offset=request.offset,
        min_score=request.min_score,
        include_pending=request.include_pending,
        record_access=request.record_access,
    )
    return {"results": results, "query": request.query, "count": len(results)}


@router.get("")
@router.get("/", include_in_schema=False)
async def list_memory(
    memory_type: str | None = Query(default=None, alias="type"),
    project_id: str | None = Query(default=None),
    scope: str | None = Query(default=None),
    statuses: list[str] | None = Query(default=None, alias="status"),
    tags: list[str] | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    items = await memory_service.list_memories(
        db,
        owner_id=_owner(auth),
        memory_type=memory_type,
        project_id=project_id,
        scope=scope,
        statuses=statuses,
        tags=tags,
        limit=limit,
        offset=offset,
    )
    return {"items": items, "count": len(items)}


@router.post("", status_code=status.HTTP_201_CREATED)
@router.post("/", status_code=status.HTTP_201_CREATED, include_in_schema=False)
async def create_memory(
    request: MemoryCreateRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    try:
        return await memory_service.create_memory(
            db,
            owner_id=_owner(auth),
            content=request.content,
            memory_type=request.type,
            tags=request.tags,
            project_id=request.project_id,
            scope=request.scope,
            source_type=request.source_type,
            source_id=request.source_id,
            importance=request.importance,
            confidence=request.confidence,
            summary=request.summary,
            structured_data=request.structured_data,
            metadata=request.metadata,
            expiration_at=request.expiration_at,
            title=request.title,
            excerpt=request.excerpt,
        )
    except memory_service.MemoryValidationError as exc:
        raise _validation_error(exc) from exc


@router.post("/projects/{project_id}/sync")
async def sync_project_memory(
    project_id: str,
    request: MemoryProjectSyncRequest | None = None,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    project = await memory_service.get_visible_project(
        db, owner_id=_owner(auth), project_id=project_id
    )
    if project is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Project not found"
        )
    knowledge = None if request is None else request.knowledge
    try:
        return await memory_service.ingest_project_knowledge(
            db,
            owner_id=_owner(auth),
            project_id=str(project.id),
            knowledge=knowledge,
        )
    except memory_service.MemoryValidationError as exc:
        code = (
            status.HTTP_404_NOT_FOUND
            if "No stored project knowledge snapshot" in str(exc)
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        raise HTTPException(status_code=code, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Item routes
# ---------------------------------------------------------------------------
@router.get("/{memory_id}")
async def get_memory(
    memory_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    item = await memory_service.get_memory(
        db, owner_id=_owner(auth), memory_id=memory_id, include_relations=True
    )
    if item is None:
        raise _not_found()
    return item


@router.patch("/{memory_id}")
async def update_memory(
    memory_id: str,
    request: MemoryUpdateRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    payload = request.model_dump(exclude_unset=True)
    if "type" in payload and "memory_type" not in payload:
        payload["memory_type"] = payload.pop("type")
    elif "type" in payload:
        payload.pop("type")
    try:
        updated = await memory_service.update_memory(
            db, owner_id=_owner(auth), memory_id=memory_id, updates=payload
        )
    except memory_service.MemoryValidationError as exc:
        raise _validation_error(exc) from exc
    if updated is None:
        raise _not_found()
    return updated


@router.post("/{memory_id}/approve")
async def approve_memory(
    memory_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    updated = await memory_service.approve_memory(
        db, owner_id=_owner(auth), memory_id=memory_id
    )
    if updated is None:
        raise _not_found()
    return updated


@router.post("/{memory_id}/reject")
async def reject_memory(
    memory_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    updated = await memory_service.reject_memory(
        db, owner_id=_owner(auth), memory_id=memory_id
    )
    if updated is None:
        raise _not_found()
    return updated


@router.get("/{memory_id}/sources")
async def get_memory_sources(
    memory_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    sources = await memory_service.get_memory_sources(
        db, owner_id=_owner(auth), memory_id=memory_id
    )
    if sources is None:
        raise _not_found()
    return sources


@router.get("/{memory_id}/relationships")
async def get_memory_relationships(
    memory_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    relationships = await memory_service.get_memory_relationships(
        db, owner_id=_owner(auth), memory_id=memory_id
    )
    if relationships is None:
        raise _not_found()
    return relationships


@router.get("/{memory_id}/access-logs")
async def get_memory_access_logs(
    memory_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    events = await memory_service.get_memory_access_logs(
        db, owner_id=_owner(auth), memory_id=memory_id, limit=limit
    )
    if events is None:
        raise _not_found()
    return events


@router.delete("/{memory_id}", response_model=DeleteResponse)
async def delete_memory(
    memory_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> DeleteResponse:
    deleted = await memory_service.delete_memory(
        db, owner_id=_owner(auth), memory_id=memory_id
    )
    if not deleted:
        raise _not_found()
    return DeleteResponse(deleted=True, id=memory_id)
