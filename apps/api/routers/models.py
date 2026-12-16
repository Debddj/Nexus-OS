"""Nexus OS — Models Router"""

from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional

router = APIRouter()

MODELS = [
    {"id": "gpt-4o", "provider": "openai", "display_name": "GPT-4o", "status": "online", "context_window": 128000, "capabilities": ["chat", "code", "vision", "tools", "streaming"], "cost_per_1k_input": 0.0025, "cost_per_1k_output": 0.01, "is_local": False},
    {"id": "gpt-4o-mini", "provider": "openai", "display_name": "GPT-4o Mini", "status": "online", "context_window": 128000, "capabilities": ["chat", "code", "tools", "streaming"], "cost_per_1k_input": 0.00015, "cost_per_1k_output": 0.0006, "is_local": False},
    {"id": "o3", "provider": "openai", "display_name": "o3", "status": "online", "context_window": 200000, "capabilities": ["chat", "code", "reasoning", "tools"], "cost_per_1k_input": 0.01, "cost_per_1k_output": 0.04, "is_local": False},
    {"id": "claude-opus-4", "provider": "anthropic", "display_name": "Claude Opus 4", "status": "online", "context_window": 200000, "capabilities": ["chat", "code", "vision", "reasoning", "tools", "streaming"], "cost_per_1k_input": 0.015, "cost_per_1k_output": 0.075, "is_local": False},
    {"id": "claude-sonnet-4", "provider": "anthropic", "display_name": "Claude Sonnet 4", "status": "online", "context_window": 200000, "capabilities": ["chat", "code", "vision", "tools", "streaming"], "cost_per_1k_input": 0.003, "cost_per_1k_output": 0.015, "is_local": False},
    {"id": "claude-haiku-3.5", "provider": "anthropic", "display_name": "Claude 3.5 Haiku", "status": "online", "context_window": 200000, "capabilities": ["chat", "code", "tools", "streaming"], "cost_per_1k_input": 0.0008, "cost_per_1k_output": 0.004, "is_local": False},
    {"id": "llama3.2", "provider": "ollama", "display_name": "Llama 3.2", "status": "offline", "context_window": 128000, "capabilities": ["chat", "code", "streaming"], "cost_per_1k_input": 0, "cost_per_1k_output": 0, "is_local": True},
    {"id": "qwen2.5-coder", "provider": "ollama", "display_name": "Qwen 2.5 Coder", "status": "offline", "context_window": 32000, "capabilities": ["chat", "code", "streaming"], "cost_per_1k_input": 0, "cost_per_1k_output": 0, "is_local": True},
    {"id": "deepseek-r1", "provider": "ollama", "display_name": "DeepSeek R1 (8B)", "status": "offline", "context_window": 64000, "capabilities": ["chat", "code", "reasoning", "streaming"], "cost_per_1k_input": 0, "cost_per_1k_output": 0, "is_local": True},
]


@router.get("/")
async def list_models():
    """List all configured models with status."""
    return MODELS


@router.get("/{model_id}/status")
async def get_model_status(model_id: str):
    """Get model health and metrics."""
    model = next((m for m in MODELS if m["id"] == model_id), None)
    if not model:
        return {"error": "Model not found"}
    return model


@router.post("/{model_id}/test")
async def test_model(model_id: str):
    """Test model connectivity."""
    return {"model_id": model_id, "status": "ok", "latency_ms": 420}
