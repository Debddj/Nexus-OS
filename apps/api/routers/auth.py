"""Nexus OS — Authentication Router."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from auth.dependencies import (
        AuthContext,
        extract_token_from_headers_and_cookies,
        get_current_auth,
    )
    from auth.service import authenticate_user, revoke_session
    from config import settings
    from database import get_db
    from schemas.auth import (
        AuthMeResponse,
        LoginRequest,
        LoginResponse,
        LogoutResponse,
        UserProfile,
    )
    from services.events import event_bus
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import (
        AuthContext,
        extract_token_from_headers_and_cookies,
        get_current_auth,
    )
    from apps.api.auth.service import authenticate_user, revoke_session
    from apps.api.config import settings
    from apps.api.database import get_db
    from apps.api.schemas.auth import (
        AuthMeResponse,
        LoginRequest,
        LoginResponse,
        LogoutResponse,
        UserProfile,
    )
    from apps.api.services.events import event_bus

router = APIRouter()


def _user_profile(user) -> UserProfile:
    return UserProfile(
        id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        role=user.role,
        is_active=user.is_active,
        created_at=user.created_at,
    )


@router.post("/login", response_model=LoginResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> LoginResponse:
    """Authenticate the Nexus OS user with Argon2id and set an HTTP-only session cookie."""
    client_ip = request.client.host if request.client else None
    user_agent = request.headers.get("user-agent")

    auth_result = await authenticate_user(
        db,
        email=payload.email,
        password=payload.password,
        ip_address=client_ip,
        user_agent=user_agent,
    )
    if auth_result is None:
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    user, session_row, raw_token = auth_result
    max_age_seconds = settings.SESSION_TTL_HOURS * 3600
    response.set_cookie(
        key=settings.SESSION_COOKIE_NAME,
        value=raw_token,
        max_age=max_age_seconds,
        httponly=True,
        samesite="lax",
        secure=settings.SESSION_COOKIE_SECURE,
        path="/",
    )

    await event_bus.emit(
        "auth.login",
        payload={"user_id": str(user.id), "email": user.email},
    )

    return LoginResponse(
        authenticated=True,
        user=_user_profile(user),
        expires_at=session_row.expires_at,
    )


@router.post("/logout", response_model=LogoutResponse)
async def logout(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> LogoutResponse:
    """Revoke the current session (if any) and clear the HTTP-only cookie."""
    raw_token = extract_token_from_headers_and_cookies(
        cookies=request.cookies,
        authorization=request.headers.get("authorization"),
    )
    client_ip = request.client.host if request.client else None
    if raw_token:
        await revoke_session(db, raw_token, ip_address=client_ip)

    response.delete_cookie(
        key=settings.SESSION_COOKIE_NAME,
        httponly=True,
        samesite="lax",
        secure=settings.SESSION_COOKIE_SECURE,
        path="/",
    )
    await event_bus.emit("auth.logout", payload={})
    return LogoutResponse(logged_out=True)


@router.get("/me", response_model=AuthMeResponse)
async def me(auth: AuthContext = Depends(get_current_auth)) -> AuthMeResponse:
    """Return the currently authenticated user and session metadata."""
    return AuthMeResponse(
        authenticated=True,
        user=_user_profile(auth.user),
        session_id=str(auth.session.id),
        expires_at=auth.session.expires_at,
    )
