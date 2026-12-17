"""Nexus OS — Authentication & session management service."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

try:
    from config import settings
    from database.models import Session as SessionModel
    from database.models import User, utc_now
    from services.audit import record_audit_log
except ImportError:  # pragma: no cover
    from apps.api.config import settings
    from apps.api.database.models import Session as SessionModel
    from apps.api.database.models import User, utc_now
    from apps.api.services.audit import record_audit_log

from .security import (
    generate_session_token,
    hash_password,
    hash_session_token,
    needs_rehash,
    verify_password,
)


def _resolve_bootstrap_password_hash() -> str:
    """Resolve Argon2id password hash from config, hashing dev password if needed."""
    configured_hash = (settings.NEXUS_ADMIN_PASSWORD_HASH or "").strip()
    if configured_hash:
        if not configured_hash.startswith("$argon2"):
            raise ValueError("NEXUS_ADMIN_PASSWORD_HASH must be an Argon2 hash")
        return configured_hash
    return hash_password(settings.NEXUS_ADMIN_PASSWORD)


async def ensure_admin_user(db: AsyncSession) -> User:
    """Ensure the single Phase 1 admin user exists in the database."""
    admin_email = settings.NEXUS_ADMIN_EMAIL.strip().lower()
    result = await db.execute(select(User).where(User.email == admin_email))
    user = result.scalar_one_or_none()
    if user is not None:
        return user

    username_base = admin_email.split("@")[0] or "admin"
    user = User(
        email=admin_email,
        username=username_base,
        display_name="Nexus Admin",
        password_hash=_resolve_bootstrap_password_hash(),
        role="owner",
        is_active=True,
        is_superuser=True,
        preferences={
            "default_model": "claude-sonnet-4",
            "default_workspace": "engineering",
            "temperature": 0.7,
        },
        status="active",
        scope="system",
    )
    db.add(user)
    await db.flush()
    await record_audit_log(
        db,
        action="auth.bootstrap_admin",
        resource=f"user:{user.id}",
        actor_id="system",
        decision="allow",
        user_id=user.id,
        details={"email": user.email},
    )
    return user


async def authenticate_user(
    db: AsyncSession,
    *,
    email: str,
    password: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> tuple[User, SessionModel, str] | None:
    """Verify credentials with Argon2id and create a persistent session row."""
    await ensure_admin_user(db)

    normalized_email = email.strip().lower()
    result = await db.execute(select(User).where(User.email == normalized_email))
    user = result.scalar_one_or_none()

    if user is None or not user.is_active or not verify_password(password, user.password_hash):
        await record_audit_log(
            db,
            action="auth.login",
            resource="session",
            actor_id=normalized_email or "anonymous",
            decision="deny",
            user_id=user.id if user else None,
            ip_address=ip_address,
            details={"reason": "invalid_credentials"},
        )
        return None

    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)

    now = utc_now()
    user.last_login_at = now

    raw_token = generate_session_token()
    token_hash = hash_session_token(raw_token, settings.NEXUS_SECRET_KEY)
    expires_at = now + timedelta(hours=settings.SESSION_TTL_HOURS)

    session_row = SessionModel(
        user_id=user.id,
        token_hash=token_hash,
        ip_address=ip_address,
        user_agent=user_agent,
        expires_at=expires_at,
        last_seen_at=now,
        status="active",
        scope="user",
    )
    db.add(session_row)
    await db.flush()

    await record_audit_log(
        db,
        action="auth.login",
        resource=f"session:{session_row.id}",
        actor_id=str(user.id),
        decision="allow",
        user_id=user.id,
        ip_address=ip_address,
        details={"email": user.email, "expires_at": expires_at.isoformat()},
    )
    return user, session_row, raw_token


async def resolve_session_user(
    db: AsyncSession,
    raw_token: str | None,
) -> tuple[User, SessionModel] | None:
    """Resolve an active, unexpired session and its associated user."""
    if not raw_token:
        return None

    token_hash = hash_session_token(raw_token, settings.NEXUS_SECRET_KEY)
    stmt = (
        select(SessionModel)
        .options(selectinload(SessionModel.user))
        .where(
            SessionModel.token_hash == token_hash,
            SessionModel.revoked_at.is_(None),
            SessionModel.status == "active",
        )
    )
    result = await db.execute(stmt)
    session_row = result.scalar_one_or_none()
    if session_row is None:
        return None

    now = utc_now()
    if session_row.expires_at <= now:
        session_row.status = "expired"
        await db.flush()
        return None

    user = session_row.user
    if user is None or not user.is_active:
        return None

    session_row.last_seen_at = now
    await db.flush()
    return user, session_row


async def revoke_session(
    db: AsyncSession,
    raw_token: str | None,
    *,
    ip_address: str | None = None,
) -> bool:
    """Revoke an existing session token and record an audit event."""
    if not raw_token:
        return False

    token_hash = hash_session_token(raw_token, settings.NEXUS_SECRET_KEY)
    stmt = select(SessionModel).where(
        SessionModel.token_hash == token_hash,
        SessionModel.revoked_at.is_(None),
    )
    result = await db.execute(stmt)
    session_row = result.scalar_one_or_none()
    if session_row is None:
        return False

    now = utc_now()
    session_row.revoked_at = now
    session_row.status = "revoked"
    await db.flush()

    await record_audit_log(
        db,
        action="auth.logout",
        resource=f"session:{session_row.id}",
        actor_id=str(session_row.user_id),
        decision="allow",
        user_id=session_row.user_id,
        ip_address=ip_address,
    )
    return True
