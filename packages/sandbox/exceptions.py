"""Typed exceptions for the Nexus OS sandbox subsystem."""

from __future__ import annotations


class SandboxError(Exception):
    """Base exception for all sandbox failures."""

    def __init__(self, message: str, *, code: str = "SANDBOX_ERROR") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


class SandboxUnavailableError(SandboxError):
    """Raised when the Docker daemon or container runtime is unavailable."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="SANDBOX_UNAVAILABLE")


class SandboxTimeoutError(SandboxError):
    """Raised when a sandbox operation exceeds its configured timeout."""

    def __init__(self, message: str, *, timeout_seconds: int | None = None) -> None:
        super().__init__(message, code="SANDBOX_TIMEOUT")
        self.timeout_seconds = timeout_seconds


class SandboxSecurityError(SandboxError):
    """Raised when a sandbox configuration or path violates security invariants."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="SANDBOX_SECURITY_ERROR")


class SandboxSessionNotFoundError(SandboxError):
    """Raised when referencing a non-existent or destroyed sandbox session."""

    def __init__(self, session_id: str) -> None:
        super().__init__(
            f"Sandbox session '{session_id}' was not found or has been destroyed.",
            code="SANDBOX_SESSION_NOT_FOUND",
        )
        self.session_id = session_id
