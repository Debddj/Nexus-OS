"""Nexus OS — Typed exceptions for the tools subsystem."""

from __future__ import annotations

from typing import Any


class ToolError(Exception):
    """Base exception for all Nexus OS tool errors."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "TOOL_ERROR",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


class ToolNotFoundError(ToolError):
    """Raised when a requested tool identifier is not registered."""

    def __init__(self, tool_id: str) -> None:
        super().__init__(
            f"Tool '{tool_id}' is not registered.",
            code="TOOL_NOT_FOUND",
            details={"tool_id": tool_id},
        )
        self.tool_id = tool_id


class ToolValidationError(ToolError):
    """Raised when tool action or input arguments fail schema/safety validation."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "TOOL_VALIDATION_ERROR",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code=code, details=details)


class ToolPathEscapeError(ToolValidationError):
    """Raised when a path escapes the allowed workspace jail or hits forbidden internals."""

    def __init__(self, raw_path: str, reason: str) -> None:
        super().__init__(
            f"Path '{raw_path}' rejected: {reason}",
            code="PATH_ESCAPE_DENIED",
            details={"path": raw_path, "reason": reason},
        )
        self.raw_path = raw_path
        self.reason = reason


class ToolPermissionDeniedError(ToolError):
    """Raised when an actor lacks permission to invoke a tool action."""

    def __init__(
        self,
        message: str,
        *,
        tool_id: str = "",
        action: str = "",
        agent_id: str = "",
        details: dict[str, Any] | None = None,
    ) -> None:
        merged_details = {
            "tool_id": tool_id,
            "action": action,
            "agent_id": agent_id,
            **(details or {}),
        }
        super().__init__(message, code="PERMISSION_DENIED", details=merged_details)
        self.tool_id = tool_id
        self.action = action
        self.agent_id = agent_id


class ToolApprovalRequiredError(ToolError):
    """Raised when a tool invocation requires explicit human-in-the-loop approval."""

    def __init__(
        self,
        *,
        approval_id: str,
        tool_id: str,
        action: str,
        resource: str,
        reason: str,
        arguments_hash: str,
    ) -> None:
        super().__init__(
            reason,
            code="APPROVAL_REQUIRED",
            details={
                "approval_id": approval_id,
                "tool_id": tool_id,
                "action": action,
                "resource": resource,
                "arguments_hash": arguments_hash,
            },
        )
        self.approval_id = approval_id
        self.tool_id = tool_id
        self.action = action
        self.resource = resource
        self.reason = reason
        self.arguments_hash = arguments_hash


class ToolExecutionError(ToolError):
    """Raised when a tool fails during execution."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "TOOL_EXECUTION_ERROR",
        exit_code: int = 1,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code=code, details=details)
        self.exit_code = exit_code


class ToolTimeoutError(ToolExecutionError):
    """Raised when a tool invocation exceeds its configured timeout."""

    def __init__(self, message: str, *, timeout_seconds: int | None = None) -> None:
        super().__init__(
            message,
            code="TOOL_TIMEOUT",
            exit_code=124,
            details={"timeout_seconds": timeout_seconds} if timeout_seconds is not None else {},
        )
        self.timeout_seconds = timeout_seconds


class ToolAdapterNotConfiguredError(ToolExecutionError):
    """Raised when an external adapter tool is invoked without a configured backend adapter."""

    def __init__(
        self,
        *,
        tool_id: str,
        action: str,
        adapter_interface: str,
    ) -> None:
        super().__init__(
            (
                f"Tool '{tool_id}' action '{action}' requires a configured "
                f"'{adapter_interface}' adapter."
            ),
            code="TOOL_ADAPTER_NOT_CONFIGURED",
            exit_code=1,
            details={
                "tool_id": tool_id,
                "action": action,
                "adapter_interface": adapter_interface,
            },
        )
        self.tool_id = tool_id
        self.action = action
        self.adapter_interface = adapter_interface
