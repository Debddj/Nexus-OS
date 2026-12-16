"""Nexus OS — Dashboards Router"""
from fastapi import APIRouter
router = APIRouter()

@router.get("/metrics/summary")
async def get_metrics_summary():
    return {
        "cpu_percent": 23,
        "memory_percent": 42,
        "gpu_percent": None,
        "active_agents": 0,
        "total_tokens_today": 0,
        "total_cost_today": 0.0,
        "requests_today": 0,
        "avg_latency_ms": 0,
        "memory_count": 0,
    }

@router.get("/metrics/usage")
async def get_usage_metrics():
    return {"data": []}
