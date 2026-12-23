"""Nexus OS — Error classification and recovery strategy resolver (Phase 6 Step 6.5)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from apps.worker.execution.models import ErrorType, RecoveryAction, WorkflowStatus

ERROR_RECOVERY_MAP: dict[ErrorType, RecoveryAction] = {
    ErrorType.NETWORK_TIMEOUT: RecoveryAction.RETRY_WITH_BACKOFF,
    ErrorType.RATE_LIMIT: RecoveryAction.WAIT_AND_RETRY,
    ErrorType.MODEL_UNAVAILABLE: RecoveryAction.SWITCH_PROVIDER,
    ErrorType.INVALID_MODEL_OUTPUT: RecoveryAction.RETRY_WITH_CORRECTION,
    ErrorType.TOOL_FAILURE: RecoveryAction.RE_EVALUATE_INVOCATION,
    ErrorType.SANDBOX_FAILURE: RecoveryAction.RECREATE_SANDBOX,
    ErrorType.REPEATED_TEST_FAILURE: RecoveryAction.ASSIGN_DEBUGGER,
    ErrorType.MISSING_USER_INFO: RecoveryAction.ASK_USER,
    ErrorType.PERMISSION_DENIED: RecoveryAction.REQUEST_APPROVAL,
}


class RecoveryPlan(BaseModel):
    """Structured recovery directive returned for a stage failure."""

    model_config = ConfigDict(extra="forbid")

    error_type: ErrorType
    action: RecoveryAction
    retryable: bool
    delay_seconds: float = 0.0
    pause_status: WorkflowStatus | None = None
    target_agent: str | None = None
    hint: str = ""


class ClassifiedWorkflowError(Exception):
    """Explicitly classified error carrying its ErrorType for durable recovery."""

    def __init__(self, error_type: ErrorType, message: str) -> None:
        super().__init__(message)
        self.error_type = error_type
        self.message = message


def classify_error_type(err: Exception | str) -> ErrorType:
    """Map an exception or error string into one of the 9 canonical ErrorTypes."""
    if isinstance(err, ClassifiedWorkflowError):
        return err.error_type
    msg = str(err).lower()
    if any(k in msg for k in ("permission denied", "unauthorized", "forbidden", "approval required")):
        return ErrorType.PERMISSION_DENIED
    if any(k in msg for k in ("missing user", "clarification required", "unspecified")):
        return ErrorType.MISSING_USER_INFO
    if any(k in msg for k in ("rate limit", "429", "too many requests")):
        return ErrorType.RATE_LIMIT
    if any(k in msg for k in ("timeout", "timed out", "connection reset", "network")):
        return ErrorType.NETWORK_TIMEOUT
    if any(k in msg for k in ("model unavailable", "provider down", "503", "service unavailable")):
        return ErrorType.MODEL_UNAVAILABLE
    if any(k in msg for k in ("invalid json", "validation error", "invalid model output", "schema")):
        return ErrorType.INVALID_MODEL_OUTPUT
    if any(k in msg for k in ("sandbox", "container died", "docker error")):
        return ErrorType.SANDBOX_FAILURE
    if any(k in msg for k in ("repeated test", "test failure", "pytest failed")):
        return ErrorType.REPEATED_TEST_FAILURE
    return ErrorType.TOOL_FAILURE


def build_recovery_plan(
    err: Exception | str,
    *,
    attempt: int = 1,
    base_backoff_seconds: float = 1.0,
) -> RecoveryPlan:
    """Compute the exact recovery action and backoff for a classified failure."""
    error_type = classify_error_type(err)
    action = ERROR_RECOVERY_MAP[error_type]
    backoff = round(base_backoff_seconds * (2 ** max(0, attempt - 1)), 2)

    if error_type == ErrorType.NETWORK_TIMEOUT:
        return RecoveryPlan(
            error_type=error_type,
            action=action,
            retryable=True,
            delay_seconds=backoff,
            hint=f"Retry with exponential backoff ({backoff}s).",
        )
    if error_type == ErrorType.RATE_LIMIT:
        wait = max(backoff * 2, 2.0)
        return RecoveryPlan(
            error_type=error_type,
            action=action,
            retryable=True,
            delay_seconds=wait,
            hint=f"Wait {wait}s for provider rate limit window then retry.",
        )
    if error_type == ErrorType.MODEL_UNAVAILABLE:
        return RecoveryPlan(
            error_type=error_type,
            action=action,
            retryable=True,
            hint="Switch to fallback provider via ModelRouter.",
        )
    if error_type == ErrorType.INVALID_MODEL_OUTPUT:
        return RecoveryPlan(
            error_type=error_type,
            action=action,
            retryable=True,
            hint="Retry stage with explicit schema correction feedback.",
        )
    if error_type == ErrorType.SANDBOX_FAILURE:
        return RecoveryPlan(
            error_type=error_type,
            action=action,
            retryable=True,
            hint="Destroy and recreate isolated Docker sandbox before retry.",
        )
    if error_type == ErrorType.REPEATED_TEST_FAILURE:
        return RecoveryPlan(
            error_type=error_type,
            action=action,
            retryable=True,
            target_agent="debugger",
            hint="Assign debugger specialist to diagnose root cause and repair.",
        )
    if error_type == ErrorType.MISSING_USER_INFO:
        return RecoveryPlan(
            error_type=error_type,
            action=action,
            retryable=False,
            pause_status=WorkflowStatus.PAUSED_MANUAL,
            hint="Pause workflow and request clarification from user.",
        )
    if error_type == ErrorType.PERMISSION_DENIED:
        return RecoveryPlan(
            error_type=error_type,
            action=action,
            retryable=False,
            pause_status=WorkflowStatus.PAUSED_APPROVAL,
            hint="Pause workflow and request explicit human approval.",
        )
    return RecoveryPlan(
        error_type=error_type,
        action=action,
        retryable=True,
        delay_seconds=backoff,
        hint="Re-evaluate tool invocation arguments and retry.",
    )
