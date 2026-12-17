"""Nexus OS — Authentication and authorization utilities."""

from .dependencies import AuthContext, authenticate_websocket, get_current_auth, get_current_user
from .security import generate_session_token, hash_password, hash_session_token, verify_password
from .service import authenticate_user, ensure_admin_user, resolve_session_user, revoke_session

__all__ = [
    "AuthContext",
    "authenticate_user",
    "authenticate_websocket",
    "ensure_admin_user",
    "generate_session_token",
    "get_current_auth",
    "get_current_user",
    "hash_password",
    "hash_session_token",
    "resolve_session_user",
    "revoke_session",
    "verify_password",
]
