"""Nexus OS — Global Search Router (DB-backed)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from auth.dependencies import AuthContext, get_current_auth
    from database import get_db
    from database.models import Artifact, Conversation, Project, Task
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, get_current_auth
    from apps.api.database import get_db
    from apps.api.database.models import Artifact, Conversation, Project, Task

router = APIRouter()


class SearchRequest(BaseModel):
    query: str
    type: str | None = None
    limit: int = Field(default=20, ge=1, le=100)


@router.post("")
@router.post("/", include_in_schema=False)
async def global_search(
    request: SearchRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    q = request.query.strip().lower()
    results: list[dict] = []

    if request.type in (None, "project"):
        projects = (await db.execute(select(Project))).scalars().all()
        for p in projects:
            if not q or q in p.name.lower() or q in (p.description or "").lower():
                results.append({"id": str(p.id), "type": "project", "title": p.name, "snippet": p.description or ""})

    if request.type in (None, "task"):
        tasks = (await db.execute(select(Task))).scalars().all()
        for t in tasks:
            if not q or q in t.title.lower() or q in (t.description or "").lower():
                results.append({"id": str(t.id), "type": "task", "title": t.title, "snippet": t.description or ""})

    if request.type in (None, "conversation"):
        convs = (
            await db.execute(select(Conversation).where(Conversation.owner_id == auth.user.id))
        ).scalars().all()
        for c in convs:
            if not q or q in c.title.lower():
                results.append({"id": str(c.id), "type": "conversation", "title": c.title, "snippet": c.summary or ""})

    if request.type in (None, "memory", "note"):
        artifacts = (await db.execute(select(Artifact))).scalars().all()
        for a in artifacts:
            content = str((a.metadata_json or {}).get("content", ""))
            if not q or q in a.name.lower() or q in content.lower():
                results.append({"id": str(a.id), "type": a.artifact_type, "title": a.name, "snippet": content[:160]})

    limited = results[: request.limit]
    return {"query": request.query, "results": limited, "total": len(limited)}
