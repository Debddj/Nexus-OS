"""Authentication dependencies for HTTP routes and WebSocket connections."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, WebSocket, status
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from config import settings
    from database import db_manager, get_db
    from database.models import Session as SessionModel
    from database.models import User
except ImportError:  # pragma: no cover
    from apps.api.config import settings
    from apps.api.database import db_manager, get_db
    from apps.api.database.models import Session as SessionModel
    from apps.api.database.models import User

from .service import resolve_session_user


@dataclass
class AuthContext:
    """Authenticated user and active session context."""

    user: User
    session: SessionModel
    raw_token: str


def extract_token_from_headers_and_cookies(
    *,
    cookies: dict[str, str],
    authorization: str | None = None,
    query_token: str | None = None,
) -> str | None:
    """Extract session token, preferring explicit Bearer/query tokens over ambient cookies."""
    if authorization:
        scheme, _, value = authorization.partition(" ")
        if scheme.lower() == "bearer" and value.strip():
            return value.strip()
    if query_token:
        return query_token
    cookie_token = cookies.get(settings.SESSION_COOKIE_NAME)
    if cookie_token:
        return cookie_token
    return None


async def get_current_auth(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> AuthContext:
    """Enforce session authentication on protected HTTP endpoints."""
    raw_token = extract_token_from_headers_and_cookies(
        cookies=request.cookies,
        authorization=request.headers.get("authorization"),
    )
    resolved = await resolve_session_user(db, raw_token)
    if resolved is None or not raw_token:
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated or session expired",
        )
    user, session_row = resolved
    return AuthContext(user=user, session=session_row, raw_token=raw_token)


async def get_current_user(
    auth: AuthContext = Depends(get_current_auth),
) -> User:
    """Return the currently authenticated User ORM instance."""
    return auth.user


async def authenticate_websocket(
    websocket: WebSocket,
    db: AsyncSession | None = None,
) -> AuthContext | None:
    """Validate WebSocket origin and session cookie/token before accepting or streaming."""
    origin = websocket.headers.get("origin")
    if origin is not None and not settings.is_allowed_origin(origin):
        return None

    raw_token = extract_token_from_headers_and_cookies(
        cookies=websocket.cookies,
        authorization=websocket.headers.get("authorization"),
        query_token=websocket.query_params.get("token"),
    )
    if not raw_token:
        return None

    if db is not None:
        resolved = await resolve_session_user(db, raw_token)
        if resolved is None:
            return None
        user, session_row = resolved
        return AuthContext(user=user, session=session_row, raw_token=raw_token)

    async with db_manager.session() as managed_db:
        resolved = await resolve_session_user(managed_db, raw_token)
        if resolved is None:
            return None
        user, session_row = resolved
        return AuthContext(user=user, session=session_row, raw_token=raw_token)
