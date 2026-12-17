"""Nexus OS — MCP Router (Protected, DB-backed)."""

from __future__ import annotations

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


class MCPServerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    transport: str = "stdio"
    tools: list[str] = Field(default_factory=list)


@router.get("/servers")
async def list_servers(
    _auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    rows = (
        await db.execute(select(Artifact).where(Artifact.artifact_type == "mcp_server"))
    ).scalars().all()
    return [
        {
            "id": str(r.id),
            "name": r.name,
            "transport": (r.metadata_json or {}).get("transport", "stdio"),
            "tools": (r.metadata_json or {}).get("tools", []),
        }
        for r in rows
    ]


@router.post("/servers", status_code=status.HTTP_201_CREATED)
async def add_server(
    payload: MCPServerCreate,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    item = Artifact(
        owner_id=auth.user.id,
        name=payload.name,
        artifact_type="mcp_server",
        metadata_json={"transport": payload.transport, "tools": payload.tools},
        status="ready",
        scope="system",
    )
    db.add(item)
    await db.flush()
    return {"id": str(item.id), "name": item.name, "transport": payload.transport}


@router.get("/servers/{server_id}/tools")
async def get_tools(
    server_id: str,
    _auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list:
    rows = (
        await db.execute(select(Artifact).where(Artifact.artifact_type == "mcp_server"))
    ).scalars().all()
    match = next((r for r in rows if str(r.id) == server_id or r.name == server_id), None)
    if match is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="MCP server not found")
    return (match.metadata_json or {}).get("tools", [])


@router.post("/discover")
async def discover_servers(_auth: AuthContext = Depends(get_current_auth)) -> dict:
    return {"discovered": []}
