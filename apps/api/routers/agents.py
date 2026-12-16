"""Nexus OS — Agents Router"""
from fastapi import APIRouter
router = APIRouter()

AGENTS = [
    {"id": "ceo", "name": "CEO Agent", "description": "High-level orchestrator", "status": "idle", "execution_count": 0, "default_model_id": "claude-opus-4"},
    {"id": "planner", "name": "Planner", "description": "Breaks tasks into subtasks", "status": "idle", "execution_count": 0, "default_model_id": "claude-sonnet-4"},
    {"id": "coder", "name": "Coding Agent", "description": "Code generation and modification", "status": "idle", "execution_count": 0, "default_model_id": "claude-sonnet-4"},
    {"id": "researcher", "name": "Research Agent", "description": "Deep research", "status": "idle", "execution_count": 0, "default_model_id": "gpt-4o"},
    {"id": "debugger", "name": "Debugger", "description": "Bug hunting", "status": "idle", "execution_count": 0, "default_model_id": "claude-sonnet-4"},
    {"id": "reviewer", "name": "Code Reviewer", "description": "Code quality review", "status": "idle", "execution_count": 0, "default_model_id": "claude-sonnet-4"},
    {"id": "terminal-agent", "name": "Terminal Agent", "description": "Command execution", "status": "idle", "execution_count": 0, "default_model_id": "claude-haiku-3.5"},
]

@router.get("/")
async def list_agents():
    return AGENTS

@router.get("/{agent_id}")
async def get_agent(agent_id: str):
    return next((a for a in AGENTS if a["id"] == agent_id), {"error": "Not found"})

@router.post("/{agent_id}/execute")
async def execute_agent(agent_id: str):
    return {"agent_id": agent_id, "execution_id": "placeholder", "status": "pending"}

@router.get("/{agent_id}/executions")
async def get_executions(agent_id: str):
    return []
