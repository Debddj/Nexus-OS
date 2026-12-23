"""Nexus OS — Audit logging helper service."""

from __future__ import annotations

import uuid
from typing import Any
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

try:
    from database.models import AuditLog
except ImportError:  # pragma: no cover
    from apps.api.database.models import AuditLog


async def record_audit_log(
    db: AsyncSession,
    *,
    action: str,
    resource: str,
    actor_id: str,
    decision: str = "allow",
    user_id: uuid.UUID | None = None,
    ip_address: str | None = None,
    trace_id: str | None = None,
    details: dict[str, Any] | None = None,
    status: str = "recorded",
    scope: str = "security",
) -> AuditLog:
    """Persist an immutable audit log entry inside the current DB session."""
    entry = AuditLog(
        user_id=user_id,
        trace_id=trace_id or f"tr_{uuid4().hex[:16]}",
        actor_id=actor_id,
        action=action,
        resource=resource,
        decision=decision,
        ip_address=ip_address,
        details=details or {},
        status=status,
        scope=scope,
    )
    db.add(entry)
    await db.flush()
    return entry
