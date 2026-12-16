"""Nexus OS — Notes Router"""
from fastapi import APIRouter
router = APIRouter()

@router.get("/")
async def list_notes():
    return []

@router.post("/")
async def create_note(title: str, content: str = ""):
    return {"id": "placeholder", "title": title, "content": content}

@router.get("/{note_id}")
async def get_note(note_id: str):
    return {"id": note_id}

@router.put("/{note_id}")
async def update_note(note_id: str, content: str = ""):
    return {"id": note_id, "updated": True}

@router.delete("/{note_id}")
async def delete_note(note_id: str):
    return {"deleted": True}
