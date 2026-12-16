"""Nexus OS — Search Router"""
from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional
router = APIRouter()

class SearchRequest(BaseModel):
    query: str
    type: Optional[str] = None
    limit: int = 20

@router.post("/")
async def global_search(request: SearchRequest):
    return {"query": request.query, "results": [], "total": 0}
