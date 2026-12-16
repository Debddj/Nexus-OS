"""Nexus OS — MCP Router"""
from fastapi import APIRouter
router = APIRouter()

@router.get("/servers")
async def list_servers():
    return []

@router.post("/servers")
async def add_server(name: str, transport: str):
    return {"id": name, "transport": transport}

@router.get("/servers/{server_id}/tools")
async def get_tools(server_id: str):
    return []

@router.post("/discover")
async def discover_servers():
    return {"discovered": []}
