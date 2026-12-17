"""Nexus OS — Argon2id password hashing and session token utilities."""

from __future__ import annotations

import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_password_hasher = PasswordHasher()


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    if not plain_password:
        raise ValueError("Password must not be empty")
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2id hash."""
    if not plain_password or not password_hash:
        return False
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    """Check whether an existing Argon2id hash should be upgraded."""
    try:
        return _password_hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return False


def generate_session_token() -> str:
    """Generate a cryptographically random URL-safe session token."""
    return secrets.token_urlsafe(48)


def hash_session_token(raw_token: str, secret_key: str = "") -> str:
    """Derive a deterministic digest for storing/looking up session tokens safely."""
    key = secret_key.encode("utf-8") if secret_key else b"nexus-os-session"
    return hmac.new(key, raw_token.encode("utf-8"), hashlib.sha256).hexdigest()
