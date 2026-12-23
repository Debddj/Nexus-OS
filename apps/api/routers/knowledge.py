"""Nexus OS — Knowledge Graph Router (Protected, DB-backed)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from auth.dependencies import AuthContext, get_current_auth
    from database import get_db
    from database.models import Artifact
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, get_current_auth
    from apps.api.database import get_db
    from apps.api.database.models import Artifact

router = APIRouter()


class KnowledgeNodeCreate(BaseModel):
    label: str = Field(min_length=1, max_length=200)
    type: str = "entity"


@router.get("/graph")
async def get_graph(
    _auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    rows = (
        await db.execute(select(Artifact).where(Artifact.artifact_type == "knowledge_node"))
    ).scalars().all()
    nodes = [
        {"id": str(r.id), "label": r.name, "type": (r.metadata_json or {}).get("node_type", "entity")}
        for r in rows
    ]
    return {"nodes": nodes, "edges": []}


@router.get("/nodes/{node_id}")
async def get_node(
    node_id: str,
    _auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    try:
        node_uuid = uuid.UUID(node_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found") from exc

    row = (
        await db.execute(
            select(Artifact).where(Artifact.id == node_uuid, Artifact.artifact_type == "knowledge_node")
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")
    return {"id": str(row.id), "label": row.name, "type": (row.metadata_json or {}).get("node_type", "entity")}


@router.post("/nodes", status_code=status.HTTP_201_CREATED)
async def create_node(
    payload: KnowledgeNodeCreate,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    node = Artifact(
        owner_id=auth.user.id,
        name=payload.label,
        artifact_type="knowledge_node",
        metadata_json={"node_type": payload.type},
        status="ready",
        scope="workspace",
    )
    db.add(node)
    await db.flush()
    return {"id": str(node.id), "label": node.name, "type": payload.type}
