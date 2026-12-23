"""Health and readiness service helpers."""

from __future__ import annotations

try:
    from database import db_manager
except ImportError:  # pragma: no cover
    from apps.api.database import db_manager


async def get_health_payload() -> dict:
    """Return the standard API health payload including database readiness."""
    if not db_manager.is_initialized:
        return {
            "status": "healthy",
            "version": "0.1.0",
            "service": "nexus-os-api",
            "database": "not_initialized",
            "checks": {"database": "not_initialized"},
        }

    db_ok = await db_manager.health_check()
    return {
        "status": "healthy" if db_ok else "degraded",
        "version": "0.1.0",
        "service": "nexus-os-api",
        "database": "healthy" if db_ok else "unhealthy",
        "checks": {"database": "ok" if db_ok else "error"},
    }
