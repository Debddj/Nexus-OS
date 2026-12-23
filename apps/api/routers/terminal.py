"""Nexus OS — Terminal Router (Sandbox-backed REST & Protected WebSocket)."""

from __future__ import annotations

import asyncio
import contextlib
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts import ErrorDetail, ErrorEnvelope
from packages.sandbox import SandboxError, SandboxUnavailableError
from packages.tools import (
    ToolApprovalRequiredError,
    ToolPermissionDeniedError,
    ToolValidationError,
    redact_secrets,
)

try:
    from auth.dependencies import AuthContext, authenticate_websocket, get_current_auth
    from database import db_manager, get_db
    from schemas.common import DeleteResponse
    from schemas.terminal import TerminalSessionCreateRequest, TerminalSessionResponse
    from services.terminal_sessions import (
        ManagedTerminalSession,
        TerminalOwnershipError,
        TerminalSessionError,
        TerminalSessionNotFoundError,
        terminal_session_manager,
    )
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, authenticate_websocket, get_current_auth
    from apps.api.database import db_manager, get_db
    from apps.api.schemas.common import DeleteResponse
    from apps.api.schemas.terminal import TerminalSessionCreateRequest, TerminalSessionResponse
    from apps.api.services.terminal_sessions import (
        ManagedTerminalSession,
        TerminalOwnershipError,
        TerminalSessionError,
        TerminalSessionNotFoundError,
        terminal_session_manager,
    )

router = APIRouter()


def _serialize_session(session: ManagedTerminalSession) -> TerminalSessionResponse:
    return TerminalSessionResponse(
        session_id=session.session_id,
        project_id=session.project_id,
        status=session.status,
        sandbox_id=session.sandbox_id,
        ws_url=f"/api/v1/terminal/ws/{session.session_id}",
        workdir=session.workdir,
        rootless=session.rootless,
        created_at=session.created_at,
        expires_at=session.expires_at,
    )


def _error_response(
    status_code: int,
    *,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    safe_msg = str(redact_secrets(message))
    safe_details = redact_secrets(details or {})
    envelope = ErrorEnvelope(
        error=ErrorDetail(
            code=code,
            message=safe_msg,
            details=safe_details if isinstance(safe_details, dict) else {},
        )
    )
    return JSONResponse(status_code=status_code, content=envelope.model_dump(mode="json"))


@router.post(
    "/sessions",
    response_model=TerminalSessionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_terminal_session(
    payload: TerminalSessionCreateRequest,
    auth: Annotated[AuthContext, Depends(get_current_auth)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> TerminalSessionResponse | JSONResponse:
    """Create and start a Docker-sandboxed terminal session bound to a project workspace."""
    try:
        session = await terminal_session_manager.create_session(
            db,
            user=auth.user,
            project_id=payload.project_id,
            cols=payload.cols,
            rows=payload.rows,
            timeout_seconds=payload.timeout_seconds,
        )
    except ToolValidationError as exc:
        return _error_response(
            status.HTTP_400_BAD_REQUEST,
            code=exc.code,
            message=exc.message,
            details=exc.details,
        )
    except ToolPermissionDeniedError as exc:
        return _error_response(
            status.HTTP_403_FORBIDDEN,
            code="PERMISSION_DENIED",
            message=exc.message,
            details=exc.details,
        )
    except ToolApprovalRequiredError as exc:
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content={
                "status": "waiting_approval",
                "code": exc.code,
                "approval_id": exc.approval_id,
                "tool_id": exc.tool_id,
                "action": exc.action,
                "resource": exc.resource,
                "reason": exc.reason,
                "error": {
                    "code": exc.code,
                    "message": str(redact_secrets(exc.reason)),
                    "details": redact_secrets({"approval_id": exc.approval_id, **exc.details}),
                },
            },
        )
    except SandboxUnavailableError as exc:
        return _error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            code=exc.code,
            message=exc.message,
        )
    except SandboxError as exc:
        return _error_response(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            code=exc.code,
            message=exc.message,
        )
    return _serialize_session(session)


@router.get("/sessions", response_model=list[TerminalSessionResponse])
async def list_terminal_sessions(
    auth: Annotated[AuthContext, Depends(get_current_auth)],
) -> list[TerminalSessionResponse]:
    """List active terminal sessions owned by the authenticated user."""
    sessions = terminal_session_manager.list_sessions(owner_id=auth.user.id)
    return [_serialize_session(s) for s in sessions]


@router.delete("/sessions/{session_id}", response_model=DeleteResponse)
async def close_terminal_session(
    session_id: str,
    auth: Annotated[AuthContext, Depends(get_current_auth)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> DeleteResponse | JSONResponse:
    """Terminate the interactive shell and destroy the underlying Docker sandbox."""
    try:
        await terminal_session_manager.close_session(db, user=auth.user, session_id=session_id)
    except TerminalSessionNotFoundError as exc:
        return _error_response(
            status.HTTP_404_NOT_FOUND,
            code=exc.code,
            message=exc.message,
        )
    except TerminalOwnershipError as exc:
        return _error_response(
            status.HTTP_403_FORBIDDEN,
            code=exc.code,
            message=exc.message,
        )
    except ToolPermissionDeniedError as exc:
        return _error_response(
            status.HTTP_403_FORBIDDEN,
            code="PERMISSION_DENIED",
            message=exc.message,
            details=exc.details,
        )
    except ToolApprovalRequiredError as exc:
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content={
                "status": "waiting_approval",
                "code": exc.code,
                "approval_id": exc.approval_id,
                "tool_id": exc.tool_id,
                "action": exc.action,
                "resource": exc.resource,
                "reason": exc.reason,
                "error": {
                    "code": exc.code,
                    "message": str(redact_secrets(exc.reason)),
                    "details": redact_secrets({"approval_id": exc.approval_id, **exc.details}),
                },
            },
        )
    except SandboxUnavailableError as exc:
        return _error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            code=exc.code,
            message=exc.message,
        )
    except SandboxError as exc:
        return _error_response(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            code=exc.code,
            message=exc.message,
        )
    return DeleteResponse(deleted=True, id=session_id)


@router.websocket("/ws/{session_id}")
async def terminal_websocket(
    websocket: WebSocket,
    session_id: str,
    project_id: Annotated[str, Query()] = "default",
    cols: Annotated[int, Query(ge=10, le=500)] = 80,
    rows: Annotated[int, Query(ge=4, le=200)] = 24,
    interactive: Annotated[bool, Query()] = True,
) -> None:
    """Protected interactive WebSocket terminal backed strictly by Docker SandboxManager."""
    auth = await authenticate_websocket(websocket)
    if auth is None:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION, reason="Unauthorized")
        return

    existing = terminal_session_manager.get_session(session_id)
    existed_before = existing is not None
    if existing is not None and existing.owner_id != auth.user.id:
        with contextlib.suppress(WebSocketDisconnect, RuntimeError):
            await websocket.close(
                code=status.WS_1008_POLICY_VIOLATION,
                reason="Session ownership mismatch",
            )
        return

    error_frame: dict[str, Any] | None = None
    session: ManagedTerminalSession | None = None

    async with db_manager.session() as db:
        try:
            session = await terminal_session_manager.attach_or_create_for_ws(
                db,
                user=auth.user,
                session_id=session_id,
                project_id=project_id,
                cols=cols,
                rows=rows,
            )
        except TerminalOwnershipError:
            with contextlib.suppress(WebSocketDisconnect, RuntimeError):
                await websocket.close(
                    code=status.WS_1008_POLICY_VIOLATION,
                    reason="Session ownership mismatch",
                )
            return
        except SandboxUnavailableError as exc:
            error_frame = {
                "type": "error",
                "session_id": session_id,
                "code": "SANDBOX_UNAVAILABLE",
                "message": str(redact_secrets(exc.message)),
            }
        except (ToolPermissionDeniedError, ToolApprovalRequiredError, ToolValidationError) as exc:
            error_frame = {
                "type": "error",
                "session_id": session_id,
                "code": exc.code,
                "message": str(redact_secrets(exc.message)),
            }
        except SandboxError as exc:
            error_frame = {
                "type": "error",
                "session_id": session_id,
                "code": exc.code,
                "message": str(redact_secrets(exc.message)),
            }

    try:
        await websocket.accept()
        if error_frame is not None or session is None:
            await websocket.send_json(
                error_frame
                or {
                    "type": "error",
                    "session_id": session_id,
                    "code": "SANDBOX_UNAVAILABLE",
                    "message": "Sandbox session could not be initialized.",
                }
            )
            await websocket.close(code=status.WS_1011_INTERNAL_ERROR)
            return

        await websocket.send_json(
            {
                "type": "connected",
                "session_id": session.session_id,
                "project_id": session.project_id,
                "workdir": session.workdir,
                "rootless": session.rootless,
            }
        )
    except (WebSocketDisconnect, RuntimeError):
        if session is not None and not existed_before:
            cleaned = False
            with contextlib.suppress(Exception):
                async with db_manager.session() as cleanup_db:
                    await terminal_session_manager.close_session(
                        cleanup_db,
                        user=auth.user,
                        session_id=session.session_id,
                    )
                cleaned = True
            if not cleaned:
                with contextlib.suppress(SandboxError):
                    await terminal_session_manager.sandbox_manager.destroy_session(
                        session.session_id
                    )
                terminal_session_manager._sessions.pop(session.session_id, None)
        return

    shell = None
    pump_task: asyncio.Task[None] | None = None
    ws_send_lock = asyncio.Lock()

    async def _send_frame(frame: dict[str, Any]) -> None:
        async with ws_send_lock:
            await websocket.send_json(frame)

    if interactive:
        try:
            shell = await terminal_session_manager.open_interactive_shell(
                session.session_id,
                cols=cols,
                rows=rows,
            )
        except SandboxUnavailableError as exc:
            await _send_frame(
                {
                    "type": "error",
                    "session_id": session.session_id,
                    "code": "SANDBOX_UNAVAILABLE",
                    "message": str(redact_secrets(exc.message)),
                }
            )
            await websocket.close(code=status.WS_1011_INTERNAL_ERROR)
            return
        except SandboxError as exc:
            await _send_frame(
                {
                    "type": "error",
                    "session_id": session.session_id,
                    "code": exc.code,
                    "message": str(redact_secrets(exc.message)),
                }
            )
            await websocket.close(code=status.WS_1011_INTERNAL_ERROR)
            return

        async def _pump_shell_output() -> None:
            assert shell is not None
            try:
                async for chunk in shell.read_events():
                    if chunk.type == "stdout":
                        await _send_frame(
                            {
                                "type": "stdout",
                                "session_id": session.session_id,
                                "data": chunk.data,
                            }
                        )
                    elif chunk.type == "stderr":
                        await _send_frame(
                            {
                                "type": "stderr",
                                "session_id": session.session_id,
                                "data": chunk.data,
                            }
                        )
                    elif chunk.type == "exit":
                        await _send_frame(
                            {
                                "type": "exit",
                                "session_id": session.session_id,
                                "exit_code": chunk.exit_code if chunk.exit_code is not None else 0,
                                "timed_out": False,
                                "duration_ms": 0,
                            }
                        )
                    elif chunk.type == "error":
                        await _send_frame(
                            {
                                "type": "error",
                                "session_id": session.session_id,
                                "code": "SHELL_STREAM_ERROR",
                                "message": str(redact_secrets(chunk.error or "Shell error")),
                            }
                        )
            except (WebSocketDisconnect, RuntimeError):
                pass

        pump_task = asyncio.create_task(_pump_shell_output())

    terminated_explicitly = False
    try:
        while True:
            try:
                frame = await websocket.receive_json()
            except WebSocketDisconnect:
                raise
            except (ValueError, TypeError, KeyError):
                await _send_frame(
                    {
                        "type": "error",
                        "session_id": session.session_id,
                        "code": "INVALID_FRAME",
                        "message": "Expected valid JSON text frame.",
                    }
                )
                continue
            except RuntimeError:
                break

            if not isinstance(frame, dict):
                await _send_frame(
                    {
                        "type": "error",
                        "session_id": session.session_id,
                        "code": "INVALID_FRAME",
                        "message": "Frame must be a JSON object.",
                    }
                )
                continue

            frame_type = str(frame.get("type") or "").strip().lower()

            if frame_type == "ping":
                await _send_frame({"type": "pong"})
                continue

            if frame_type == "input":
                if not interactive or shell is None or shell.closed:
                    await _send_frame(
                        {
                            "type": "error",
                            "session_id": session.session_id,
                            "code": "SHELL_NOT_ACTIVE",
                            "message": "Interactive shell is not active for this session.",
                        }
                    )
                    continue
                data = frame.get("data", "")
                try:
                    async with db_manager.session() as db:
                        await terminal_session_manager.send_input(
                            db,
                            user=auth.user,
                            session_id=session.session_id,
                            shell=shell,
                            data=str(data),
                        )
                except (
                    ToolPermissionDeniedError,
                    ToolApprovalRequiredError,
                    ToolValidationError,
                    TerminalSessionError,
                    SandboxError,
                ) as exc:
                    err_msg = getattr(exc, "message", None) or getattr(exc, "reason", None) or str(exc)
                    await _send_frame(
                        {
                            "type": "error",
                            "session_id": session.session_id,
                            "code": getattr(exc, "code", "PERMISSION_DENIED"),
                            "message": str(redact_secrets(err_msg)),
                        }
                    )
                continue

            if frame_type == "resize":
                new_cols = frame.get("cols")
                new_rows = frame.get("rows")
                if not isinstance(new_cols, int) or not isinstance(new_rows, int):
                    await _send_frame(
                        {
                            "type": "error",
                            "session_id": session.session_id,
                            "code": "INVALID_RESIZE",
                            "message": "cols and rows must be integers.",
                        }
                    )
                    continue
                if shell is not None and not shell.closed:
                    try:
                        await shell.resize(new_cols, new_rows)
                        session.cols = new_cols
                        session.rows = new_rows
                    except SandboxError as exc:
                        await _send_frame(
                            {
                                "type": "error",
                                "session_id": session.session_id,
                                "code": exc.code,
                                "message": str(redact_secrets(exc.message)),
                            }
                        )
                continue

            if frame_type == "signal":
                sig = str(frame.get("signal") or "SIGINT")
                if shell is not None and not shell.closed:
                    try:
                        await shell.signal(sig)
                    except SandboxError as exc:
                        await _send_frame(
                            {
                                "type": "error",
                                "session_id": session.session_id,
                                "code": exc.code,
                                "message": str(redact_secrets(exc.message)),
                            }
                        )
                continue

            if frame_type == "exec":
                command = str(frame.get("command") or "")
                if not command.strip():
                    await _send_frame(
                        {
                            "type": "error",
                            "session_id": session.session_id,
                            "code": "INVALID_COMMAND",
                            "message": "Command must not be empty.",
                        }
                    )
                    continue
                raw_timeout = frame.get("timeout_seconds")
                timeout_sec: int | None = None
                if raw_timeout is not None:
                    if (
                        not isinstance(raw_timeout, int)
                        or isinstance(raw_timeout, bool)
                        or raw_timeout < 1
                        or raw_timeout > 600
                    ):
                        await _send_frame(
                            {
                                "type": "error",
                                "session_id": session.session_id,
                                "code": "INVALID_TIMEOUT",
                                "message": "timeout_seconds must be an integer between 1 and 600.",
                            }
                        )
                        continue
                    timeout_sec = raw_timeout

                cmd_result = None
                exec_err: dict[str, Any] | None = None
                async with db_manager.session() as db:
                    try:
                        cmd_result = await terminal_session_manager.exec_in_session(
                            db,
                            user=auth.user,
                            session_id=session.session_id,
                            command=command,
                            timeout_seconds=timeout_sec,
                        )
                    except (
                        ToolPermissionDeniedError,
                        ToolApprovalRequiredError,
                        ToolValidationError,
                        SandboxError,
                        TerminalOwnershipError,
                        TerminalSessionNotFoundError,
                    ) as exc:
                        exec_err = {
                            "type": "error",
                            "session_id": session.session_id,
                            "code": getattr(exc, "code", "EXEC_ERROR"),
                            "message": str(redact_secrets(str(exc))),
                        }

                if exec_err is not None:
                    await _send_frame(exec_err)
                    continue

                if cmd_result is not None:
                    if cmd_result.stdout:
                        await _send_frame(
                            {
                                "type": "stdout",
                                "session_id": session.session_id,
                                "data": cmd_result.stdout,
                            }
                        )
                    if cmd_result.stderr:
                        await _send_frame(
                            {
                                "type": "stderr",
                                "session_id": session.session_id,
                                "data": cmd_result.stderr,
                            }
                        )
                    await _send_frame(
                        {
                            "type": "exit",
                            "session_id": session.session_id,
                            "exit_code": cmd_result.exit_code,
                            "timed_out": cmd_result.timed_out,
                            "duration_ms": cmd_result.duration_ms,
                        }
                    )
                continue

            if frame_type == "terminate":
                terminated_explicitly = True
                if pump_task is not None and not pump_task.done():
                    pump_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await pump_task
                    pump_task = None

                term_err: dict[str, Any] | None = None
                async with db_manager.session() as db:
                    try:
                        await terminal_session_manager.close_session(
                            db,
                            user=auth.user,
                            session_id=session.session_id,
                        )
                    except (
                        ToolPermissionDeniedError,
                        ToolApprovalRequiredError,
                        SandboxError,
                        TerminalOwnershipError,
                        TerminalSessionNotFoundError,
                    ) as exc:
                        term_err = {
                            "type": "error",
                            "session_id": session.session_id,
                            "code": getattr(exc, "code", "TERMINATE_ERROR"),
                            "message": str(redact_secrets(str(exc))),
                        }

                if term_err is not None:
                    await _send_frame(term_err)
                else:
                    await _send_frame(
                        {
                            "type": "closed",
                            "session_id": session.session_id,
                            "reason": "terminated",
                        }
                    )
                    await websocket.close(code=status.WS_1000_NORMAL_CLOSURE)
                break

            await _send_frame(
                {
                    "type": "error",
                    "session_id": session.session_id,
                    "code": "UNKNOWN_FRAME_TYPE",
                    "message": f"Unsupported frame type: {frame_type!r}",
                }
            )
    except WebSocketDisconnect:
        pass
    finally:
        if pump_task is not None and not pump_task.done():
            pump_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await pump_task
        if not terminated_explicitly and shell is not None:
            # Close WS interactive stream pump while keeping sandbox container alive until TTL.
            await terminal_session_manager.detach_shell(session.session_id, shell=shell)
