"""Health and readiness service helpers."""


def get_health_payload() -> dict:
    """Return the standard API health payload."""
    return {
        "status": "healthy",
        "version": "0.1.0",
        "service": "nexus-os-api",
    }
