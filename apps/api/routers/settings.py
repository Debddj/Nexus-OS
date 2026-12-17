"""Nexus OS — Settings Router (DB-backed user preferences)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from auth.dependencies import AuthContext, get_current_auth
    from config import settings as app_settings
    from database import get_db
    from schemas.domain import SettingsResponse, SettingsUpdateRequest
    from services.audit import record_audit_log
    from services.events import event_bus
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, get_current_auth
    from apps.api.config import settings as app_settings
    from apps.api.database import get_db
    from apps.api.schemas.domain import SettingsResponse, SettingsUpdateRequest
    from apps.api.services.audit import record_audit_log
    from apps.api.services.events import event_bus

router = APIRouter()


def _to_settings_response(auth: AuthContext) -> SettingsResponse:
    prefs = auth.user.preferences or {}
    return SettingsResponse(
        default_model=str(prefs.get("default_model", "claude-sonnet-4")),
        default_workspace=str(prefs.get("default_workspace", "engineering")),
        temperature=float(prefs.get("temperature", 0.7)),
        admin_email=auth.user.email,
        session_ttl_hours=app_settings.SESSION_TTL_HOURS,
    )


@router.get("", response_model=SettingsResponse)
@router.get("/", response_model=SettingsResponse, include_in_schema=False)
async def get_settings(auth: AuthContext = Depends(get_current_auth)) -> SettingsResponse:
    """Return user settings persisted in PostgreSQL/SQLite."""
    return _to_settings_response(auth)


@router.put("", response_model=SettingsResponse)
@router.put("/", response_model=SettingsResponse, include_in_schema=False)
async def update_settings(
    payload: SettingsUpdateRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> SettingsResponse:
    """Update user preferences in database and record audit log."""
    prefs = dict(auth.user.preferences or {})
    updates = payload.model_dump(exclude_unset=True)
    prefs.update(updates)
    auth.user.preferences = prefs
    await db.flush()

    await record_audit_log(
        db,
        action="settings.update",
        resource=f"user:{auth.user.id}:preferences",
        actor_id=str(auth.user.id),
        user_id=auth.user.id,
        details=updates,
    )
    await event_bus.emit("settings.updated", payload=updates)
    return _to_settings_response(auth)
