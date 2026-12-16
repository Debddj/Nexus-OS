"""Authentication dependency stubs for Nexus OS API."""

from typing import Optional
from fastapi import Header


async def get_current_user(authorization: Optional[str] = Header(default=None)) -> dict:
    """Resolve the active local user context (placeholder for token verification)."""
    return {
        "user_id": "local-owner",
        "authenticated": bool(authorization),
    }
