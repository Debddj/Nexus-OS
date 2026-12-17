"""Nexus OS — Memory Router (DB-backed via Artifacts memory records)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from auth.dependencies import AuthContext, get_current_auth
    from database import get_db
    from database.models import Artifact
    from schemas.common import DeleteResponse
    from schemas.domain import MemoryCreateRequest, MemorySearchRequest
    from services.events import event_bus
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, get_current_auth
    from apps.api.database import get_db
    from apps.api.database.models import Artifact
    from apps.api.schemas.common import DeleteResponse
    from apps.api.schemas.domain import MemoryCreateRequest, MemorySearchRequest
    from apps.api.services.events import event_bus

router = APIRouter()


def _serialize_memory(item: Artifact) -> dict:
    meta = item.metadata_json or {}
    return {
        "id": str(item.id),
        "content": meta.get("content", ""),
        "type": meta.get("memory_type", "semantic"),
        "tags": meta.get("tags", []),
        "created_at": item.created_at,
        "updated_at": item.updated_at,
    }


@router.get("/graph")
async def get_knowledge_graph(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    stmt = (
        select(Artifact)
        .where(
            Artifact.artifact_type == "memory",
            (Artifact.owner_id == auth.user.id) | (Artifact.owner_id.is_(None)),
        )
        .order_by(Artifact.created_at.desc())
        .limit(50)
    )
    rows = (await db.execute(stmt)).scalars().all()
    nodes = [
        {
            "id": str(r.id),
            "label": r.name,
            "type": (r.metadata_json or {}).get("memory_type", "semantic"),
        }
        for r in rows
    ]
    return {"nodes": nodes, "edges": []}


@router.post("/search")
async def search_memory(
    request: MemorySearchRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    stmt = (
        select(Artifact)
        .where(
            Artifact.artifact_type == "memory",
            (Artifact.owner_id == auth.user.id) | (Artifact.owner_id.is_(None)),
        )
        .order_by(Artifact.created_at.desc())
    )
    rows = (await db.execute(stmt)).scalars().all()
    q = request.query.strip().lower()
    results = []
    for row in rows:
        data = _serialize_memory(row)
        if request.type and data["type"] != request.type:
            continue
        if q and q not in data["content"].lower() and q not in row.name.lower():
            continue
        results.append(data)
        if len(results) >= request.limit:
            break
    return {"results": results, "query": request.query}


@router.post("", status_code=status.HTTP_201_CREATED)
@router.post("/", status_code=status.HTTP_201_CREATED, include_in_schema=False)
async def create_memory(
    request: MemoryCreateRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    content = request.content.strip()
    artifact = Artifact(
        owner_id=auth.user.id,
        name=content[:80] or "Memory Note",
        artifact_type="memory",
        mime_type="text/plain",
        size_bytes=len(content.encode("utf-8")),
        metadata_json={
            "content": content,
            "memory_type": request.type,
            "tags": request.tags,
        },
        status="ready",
        scope="personal",
    )
    db.add(artifact)
    await db.flush()
    data = _serialize_memory(artifact)
    await event_bus.emit("memory.created", payload={"memory_id": data["id"], "type": data["type"]})
    return data


@router.get("/{memory_id}")
async def get_memory(
    memory_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    try:
        mem_uuid = uuid.UUID(memory_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found") from exc

    stmt = select(Artifact).where(
        Artifact.id == mem_uuid,
        Artifact.artifact_type == "memory",
        (Artifact.owner_id == auth.user.id) | (Artifact.owner_id.is_(None)),
    )
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found")
    return _serialize_memory(row)


@router.delete("/{memory_id}", response_model=DeleteResponse)
async def delete_memory(
    memory_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> DeleteResponse:
    try:
        mem_uuid = uuid.UUID(memory_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found") from exc

    stmt = select(Artifact).where(
        Artifact.id == mem_uuid,
        Artifact.artifact_type == "memory",
        (Artifact.owner_id == auth.user.id) | (Artifact.owner_id.is_(None)),
    )
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found")
    await db.delete(row)
    await db.flush()
    return DeleteResponse(deleted=True, id=memory_id)
