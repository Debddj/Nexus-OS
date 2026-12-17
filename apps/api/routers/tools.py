"""Nexus OS — Tool Registry, Invocation, and Execution History Router."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts import ErrorDetail, ErrorEnvelope
from packages.tools import (
    ToolAdapterNotConfiguredError,
    ToolApprovalRequiredError,
    ToolExecutionError,
    ToolNotFoundError,
    ToolPermissionDeniedError,
    ToolTimeoutError,
    ToolValidationError,
    redact_secrets,
)

try:
    from auth.dependencies import AuthContext, get_current_auth
    from database import get_db
    from schemas.tools import (
        ToolApprovalPendingResponse,
        ToolDefinitionResponse,
        ToolExecutionResponse,
        ToolInvokeRequest,
        ToolInvokeResponse,
    )
    from services.tools import SQLAlchemyExecutionHistoryStore, tool_service
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, get_current_auth
    from apps.api.database import get_db
    from apps.api.schemas.tools import (
        ToolApprovalPendingResponse,
        ToolDefinitionResponse,
        ToolExecutionResponse,
        ToolInvokeRequest,
        ToolInvokeResponse,
    )
    from apps.api.services.tools import SQLAlchemyExecutionHistoryStore, tool_service

router = APIRouter()


def _error_response(
    status_code: int,
    *,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    safe_message = str(redact_secrets(message))
    safe_details = redact_secrets(details or {})
    envelope = ErrorEnvelope(
        error=ErrorDetail(
            code=code,
            message=safe_message,
            details=safe_details if isinstance(safe_details, dict) else {},
        )
    )
    return JSONResponse(status_code=status_code, content=envelope.model_dump(mode="json"))


@router.get("", response_model=list[ToolDefinitionResponse])
@router.get("/", response_model=list[ToolDefinitionResponse], include_in_schema=False)
async def list_tools(
    _auth: Annotated[AuthContext, Depends(get_current_auth)],
) -> list[ToolDefinitionResponse]:
    """Return metadata for all registered tools."""
    definitions = tool_service.list_definitions()
    return [
        ToolDefinitionResponse.model_validate(defn.model_dump(mode="json"))
        for defn in definitions
    ]


@router.get("/executions", response_model=list[ToolExecutionResponse])
async def list_tool_executions(
    auth: Annotated[AuthContext, Depends(get_current_auth)],
    db: Annotated[AsyncSession, Depends(get_db)],
    agent_id: Annotated[str | None, Query()] = None,
    tool_id: Annotated[str | None, Query()] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[ToolExecutionResponse]:
    """List redacted tool execution history records."""
    is_owner = auth.user.is_superuser or (auth.user.role or "").lower().strip() == "owner"
    store = SQLAlchemyExecutionHistoryStore(db)
    records = await store.list_records(
        agent_id=agent_id,
        tool_id=tool_id,
        status=status_filter,
        limit=limit,
        owner_id=None if is_owner else auth.user.id,
    )
    return [
        ToolExecutionResponse(
            invocation_id=rec.invocation_id,
            calling_agent=rec.calling_agent,
            tool_id=rec.tool_id,
            action=rec.action,
            sanitized_input=rec.sanitized_input,
            started_at=rec.started_at,
            ended_at=rec.ended_at,
            duration_ms=rec.duration_ms,
            output_reference=rec.output_reference,
            output_summary=rec.output_summary,
            exit_code=rec.exit_code,
            error=rec.error,
            permission_level=rec.permission_level.value,
            permission_decision=rec.permission_decision.value,
            approval_id=rec.approval_id,
            status=rec.status,
            project_id=rec.project_id,
            task_id=rec.task_id,
            execution_id=rec.execution_id,
        )
        for rec in records
    ]


@router.post(
    "/{tool_id}/invoke",
    response_model=ToolInvokeResponse,
    responses={
        202: {"model": ToolApprovalPendingResponse},
        400: {"model": ErrorEnvelope},
        403: {"model": ErrorEnvelope},
        404: {"model": ErrorEnvelope},
        503: {"model": ErrorEnvelope},
        504: {"model": ErrorEnvelope},
    },
)
async def invoke_tool(
    tool_id: str,
    payload: ToolInvokeRequest,
    auth: Annotated[AuthContext, Depends(get_current_auth)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ToolInvokeResponse | JSONResponse:
    """Invoke a tool action through PermissionManager, ToolExecutor, and ExecutionHistory."""
    try:
        result = await tool_service.invoke(
            db,
            user=auth.user,
            tool_id=tool_id,
            action=payload.action,
            arguments=payload.arguments,
            agent_id=payload.agent_id,
            project_id=payload.project_id,
            task_id=payload.task_id,
            approval_id=payload.approval_id,
            timeout_seconds=payload.timeout_seconds,
        )
    except ToolNotFoundError as exc:
        return _error_response(
            status.HTTP_404_NOT_FOUND,
            code=exc.code,
            message=exc.message,
            details=exc.details,
        )
    except ToolApprovalRequiredError as exc:
        pending = ToolApprovalPendingResponse(
            invocation_id=str(exc.details.get("invocation_id") or ""),
            status="waiting_approval",
            approval_id=exc.approval_id,
            tool_id=exc.tool_id,
            action=exc.action,
            resource=exc.resource,
            reason=exc.reason,
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=pending.model_dump(mode="json"),
        )
    except ToolPermissionDeniedError as exc:
        return _error_response(
            status.HTTP_403_FORBIDDEN,
            code="PERMISSION_DENIED",
            message=exc.message,
            details=exc.details,
        )
    except ToolValidationError as exc:
        return _error_response(
            status.HTTP_400_BAD_REQUEST,
            code=exc.code,
            message=exc.message,
            details=exc.details,
        )
    except ToolTimeoutError as exc:
        return _error_response(
            status.HTTP_504_GATEWAY_TIMEOUT,
            code=exc.code,
            message=exc.message,
            details=exc.details,
        )
    except ToolAdapterNotConfiguredError as exc:
        return _error_response(
            status.HTTP_501_NOT_IMPLEMENTED,
            code=exc.code,
            message=exc.message,
            details=exc.details,
        )
    except ToolExecutionError as exc:
        http_status = (
            status.HTTP_503_SERVICE_UNAVAILABLE
            if exc.code == "SANDBOX_UNAVAILABLE"
            else status.HTTP_422_UNPROCESSABLE_ENTITY
        )
        return _error_response(
            http_status,
            code=exc.code,
            message=exc.message,
            details=exc.details,
        )

    return ToolInvokeResponse(
        invocation_id=result.invocation_id or "",
        tool_id=result.tool_id,
        action=result.action,
        status="completed" if result.success else "failed",
        success=result.success,
        exit_code=result.exit_code,
        output=redact_secrets(result.output) if isinstance(result.output, dict) else {},
        output_reference=result.output_reference,
        error=redact_secrets(result.error) if result.error is not None else None,
        duration_ms=result.duration_ms,
    )
