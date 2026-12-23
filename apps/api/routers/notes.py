"""Nexus OS — Notes Router (DB-backed via Artifacts note records)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from auth.dependencies import AuthContext, get_current_auth
    from database import get_db
    from database.models import Artifact, utc_now
    from schemas.common import DeleteResponse
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, get_current_auth
    from apps.api.database import get_db
    from apps.api.database.models import Artifact, utc_now
    from apps.api.schemas.common import DeleteResponse

router = APIRouter()


class NoteCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    content: str = ""
    tags: list[str] = Field(default_factory=list)


class NoteUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    content: str | None = None
    tags: list[str] | None = None


def _serialize_note(item: Artifact) -> dict:
    meta = item.metadata_json or {}
    return {
        "id": str(item.id),
        "title": item.name,
        "content": meta.get("content", ""),
        "tags": meta.get("tags", []),
        "created_at": item.created_at,
        "updated_at": item.updated_at,
    }


@router.get("")
@router.get("/", include_in_schema=False)
async def list_notes(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    stmt = (
        select(Artifact)
        .where(
            Artifact.artifact_type == "note",
            (Artifact.owner_id == auth.user.id) | (Artifact.owner_id.is_(None)),
        )
        .order_by(Artifact.updated_at.desc())
    )
    rows = (await db.execute(stmt)).scalars().all()
    return [_serialize_note(r) for r in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
@router.post("/", status_code=status.HTTP_201_CREATED, include_in_schema=False)
async def create_note(
    payload: NoteCreateRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    note = Artifact(
        owner_id=auth.user.id,
        name=payload.title,
        artifact_type="note",
        mime_type="text/markdown",
        size_bytes=len(payload.content.encode("utf-8")),
        metadata_json={"content": payload.content, "tags": payload.tags},
        status="ready",
        scope="personal",
    )
    db.add(note)
    await db.flush()
    return _serialize_note(note)


@router.get("/{note_id}")
async def get_note(
    note_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    try:
        note_uuid = uuid.UUID(note_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Note not found") from exc

    row = (
        await db.execute(
            select(Artifact).where(
                Artifact.id == note_uuid,
                Artifact.artifact_type == "note",
                (Artifact.owner_id == auth.user.id) | (Artifact.owner_id.is_(None)),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Note not found")
    return _serialize_note(row)


@router.put("/{note_id}")
async def update_note(
    note_id: str,
    payload: NoteUpdateRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    try:
        note_uuid = uuid.UUID(note_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Note not found") from exc

    row = (
        await db.execute(
            select(Artifact).where(
                Artifact.id == note_uuid,
                Artifact.artifact_type == "note",
                (Artifact.owner_id == auth.user.id) | (Artifact.owner_id.is_(None)),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Note not found")

    meta = dict(row.metadata_json or {})
    if payload.title is not None:
        row.name = payload.title
    if payload.content is not None:
        meta["content"] = payload.content
        row.size_bytes = len(payload.content.encode("utf-8"))
    if payload.tags is not None:
        meta["tags"] = payload.tags
    row.metadata_json = meta
    row.updated_at = utc_now()
    await db.flush()
    return _serialize_note(row)


@router.delete("/{note_id}", response_model=DeleteResponse)
async def delete_note(
    note_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> DeleteResponse:
    try:
        note_uuid = uuid.UUID(note_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Note not found") from exc

    row = (
        await db.execute(
            select(Artifact).where(
                Artifact.id == note_uuid,
                Artifact.artifact_type == "note",
                (Artifact.owner_id == auth.user.id) | (Artifact.owner_id.is_(None)),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Note not found")
    await db.delete(row)
    await db.flush()
    return DeleteResponse(deleted=True, id=note_id)
