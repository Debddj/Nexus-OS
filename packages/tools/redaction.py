"""Nexus OS — Secret redaction utilities for tool inputs, outputs, history, and logs."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel

REDACTED_PLACEHOLDER = "[REDACTED]"

SENSITIVE_KEY_SUBSTRINGS: tuple[str, ...] = (
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "access_key",
    "secret_key",
    "private_key",
    "authorization",
    "cookie",
    "set_cookie",
    "credential",
    "dsn",
    "connection_string",
    "master_key",
    "bearer",
)

_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.MULTILINE,
)
_PRIVATE_KEY_UNCLOSED_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*$",
    re.MULTILINE,
)
_SK_KEY_RE = re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{16,}\b")
_GH_TOKEN_RE = re.compile(
    r"\b(?:ghp|gho)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b"
)
_JWT_RE = re.compile(
    r"\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}(?:\.[A-Za-z0-9_-]{6,})?\b"
)
_BEARER_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9+/._=-]{10,}")
_DSN_SCHEMES = (
    r"(?:postgres(?:ql)?(?:\+[a-z0-9_]+)?|mysql(?:\+[a-z0-9_]+)?|"
    r"mongodb(?:\+srv)?|rediss?|amqp|https?|ssh)"
)
_DSN_USER_PASS_RE = re.compile(
    rf"(?i)\b({_DSN_SCHEMES})://([^:\s/@]*):([^@\s]+)@"
)
_DSN_USER_ONLY_RE = re.compile(
    rf"(?i)\b({_DSN_SCHEMES})://([^:\s/@]+)@"
)
_KV_SECRET_RE = re.compile(
    r"(?i)\b([a-z0-9_]*(?:password|passwd|pwd|api_key|apikey|access_key|"
    r"secret_key|private_key|token|secret))\s*=\s*"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s'\"]+)"
)


def _is_sensitive_key(key: str) -> bool:
    normalized = key.lower().strip()
    return any(substr in normalized for substr in SENSITIVE_KEY_SUBSTRINGS)


def redact_text(text: str) -> str:
    """Redact known secret patterns inside a string value."""
    if not text:
        return text
    redacted = _PRIVATE_KEY_RE.sub(REDACTED_PLACEHOLDER, text)
    redacted = _PRIVATE_KEY_UNCLOSED_RE.sub(REDACTED_PLACEHOLDER, redacted)
    redacted = _DSN_USER_PASS_RE.sub(rf"\1://\2:{REDACTED_PLACEHOLDER}@", redacted)
    redacted = _DSN_USER_ONLY_RE.sub(rf"\1://{REDACTED_PLACEHOLDER}@", redacted)
    redacted = _BEARER_RE.sub(f"Bearer {REDACTED_PLACEHOLDER}", redacted)
    redacted = _JWT_RE.sub(REDACTED_PLACEHOLDER, redacted)
    redacted = _SK_KEY_RE.sub(REDACTED_PLACEHOLDER, redacted)
    redacted = _GH_TOKEN_RE.sub(REDACTED_PLACEHOLDER, redacted)
    redacted = _KV_SECRET_RE.sub(rf"\1={REDACTED_PLACEHOLDER}", redacted)
    return redacted


class SecretRedactor:
    """Recursive secret redactor for arbitrary structured payloads."""

    def redact(self, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, str):
            return redact_text(value)
        if isinstance(value, bytes):
            return redact_text(value.decode("utf-8", errors="replace"))
        if isinstance(value, BaseModel):
            return self.redact(value.model_dump(mode="json"))
        if isinstance(value, dict):
            result: dict[Any, Any] = {}
            for key, item in value.items():
                if isinstance(key, str) and _is_sensitive_key(key):
                    result[key] = REDACTED_PLACEHOLDER
                else:
                    result[key] = self.redact(item)
            return result
        if isinstance(value, list):
            return [self.redact(item) for item in value]
        if isinstance(value, tuple):
            return [self.redact(item) for item in value]
        if isinstance(value, set):
            return [self.redact(item) for item in value]
        return value


_DEFAULT_REDACTOR = SecretRedactor()


def redact_secrets(value: Any) -> Any:
    """Redact sensitive keys and secret patterns recursively from any Python object."""
    return _DEFAULT_REDACTOR.redact(value)
