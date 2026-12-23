"""Nexus OS — Terminal Session Manager backed strictly by SandboxManager."""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts import PermissionOutcome
from packages.sandbox import (
    CommandResult,
    InteractiveShellSession,
    NetworkPolicy,
    ResourceLimits,
    SandboxConfig,
    SandboxError,
    SandboxManager,
    SandboxSessionNotFoundError,
)
from packages.tools import (
    PermissionManager,
    TerminalTool,
    ToolApprovalRequiredError,
    ToolExecutionRecord,
    ToolPermissionDeniedError,
    ToolValidationError,
    human_principal_profile,
    redact_secrets,
)

try:
    from config import settings
    from database.models import User, utc_now
    from services.audit import record_audit_log
    from services.tools import (
        SQLAlchemyApprovalStore,
        SQLAlchemyExecutionHistoryStore,
        load_active_policies,
        resolve_project_workspace,
        shared_sandbox_manager,
    )
except ImportError:  # pragma: no cover
    from apps.api.config import settings
    from apps.api.database.models import User, utc_now
    from apps.api.services.audit import record_audit_log
    from apps.api.services.tools import (
        SQLAlchemyApprovalStore,
        SQLAlchemyExecutionHistoryStore,
        load_active_policies,
        resolve_project_workspace,
        shared_sandbox_manager,
    )

_SESSION_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")


class TerminalSessionError(Exception):
    """Base error for terminal session orchestration."""

    def __init__(self, message: str, *, code: str = "TERMINAL_ERROR") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


class TerminalOwnershipError(TerminalSessionError):
    """Raised when an authenticated user attempts to access another user's session."""

    def __init__(self, message: str = "Session ownership mismatch") -> None:
        super().__init__(message, code="SESSION_OWNERSHIP_MISMATCH")


class TerminalSessionNotFoundError(TerminalSessionError):
    """Raised when a terminal session does not exist."""

    def __init__(self, session_id: str) -> None:
        super().__init__(
            f"Terminal session '{session_id}' was not found.",
            code="TERMINAL_SESSION_NOT_FOUND",
        )
        self.session_id = session_id


@dataclass
class ManagedTerminalSession:
    """Tracked terminal session bound to a user and an isolated Docker sandbox."""

    session_id: str
    owner_id: uuid.UUID
    principal_id: str
    project_id: str
    sandbox_id: str | None
    workspace_path: Path
    cols: int
    rows: int
    status: str
    workdir: str
    rootless: bool
    created_at: datetime
    expires_at: datetime
    active_shell: InteractiveShellSession | None = None


def validate_terminal_session_id(session_id: str | None) -> str:
    """Validate terminal session identifier against path traversal and control characters."""
    cleaned = (session_id or "").strip()
    if not cleaned or ".." in cleaned or not _SESSION_ID_RE.match(cleaned):
        raise ToolValidationError(
            f"Invalid terminal session_id {session_id!r}: "
            "must match ^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$"
        )
    return cleaned


class TerminalSessionManager:
    """Coordinates authenticated WebSocket/REST terminal sessions with SandboxManager."""

    def __init__(self, *, sandbox_manager: SandboxManager | None = None) -> None:
        self._sandbox_manager = sandbox_manager or shared_sandbox_manager
        self._terminal_tool = TerminalTool(
            sandbox_manager=self._sandbox_manager,
            default_image=settings.SANDBOX_DEFAULT_IMAGE,
        )
        self._sessions: dict[str, ManagedTerminalSession] = {}
        self._lock = asyncio.Lock()

    @property
    def sandbox_manager(self) -> SandboxManager:
        return self._sandbox_manager

    def configure(self, *, sandbox_manager: SandboxManager) -> None:
        """Replace the underlying SandboxManager (used by tests and custom runtimes)."""
        self._sandbox_manager = sandbox_manager
        self._terminal_tool = TerminalTool(
            sandbox_manager=sandbox_manager,
            default_image=settings.SANDBOX_DEFAULT_IMAGE,
        )

    def reset(self) -> None:
        """Reset tracked sessions and restore default shared SandboxManager."""
        self._sessions.clear()
        self.configure(sandbox_manager=shared_sandbox_manager)

    def _build_sandbox_config(
        self,
        *,
        project_id: str,
        principal_id: str,
        workspace_path: Path,
        timeout_seconds: int | None = None,
    ) -> SandboxConfig:
        effective_timeout = timeout_seconds or settings.SANDBOX_DEFAULT_TIMEOUT_SECONDS
        net_enabled = bool(settings.SANDBOX_NETWORK_ENABLED)
        return SandboxConfig(
            project_id=project_id,
            agent_id=principal_id,
            workspace_host_path=workspace_path,
            image=settings.SANDBOX_DEFAULT_IMAGE,
            resources=ResourceLimits(
                cpus=settings.SANDBOX_CPU_LIMIT,
                memory_mb=settings.SANDBOX_MEMORY_LIMIT_MB,
                memory_swap_mb=settings.SANDBOX_MEMORY_LIMIT_MB,
                pids_limit=settings.SANDBOX_PIDS_LIMIT,
            ),
            network=NetworkPolicy(
                enabled=net_enabled,
                mode="bridge" if net_enabled else "none",
            ),
            default_timeout_seconds=effective_timeout,
            idle_ttl_seconds=settings.SANDBOX_IDLE_TTL_SECONDS,
        )

    async def _authorize_action(
        self,
        db: AsyncSession,
        *,
        user: User,
        action: str,
        arguments: dict[str, Any],
        project_id: str,
    ) -> tuple[str, SQLAlchemyExecutionHistoryStore, str]:
        """Evaluate PermissionManager for terminal:<action>, create ToolExecution & AuditLog."""
        principal = human_principal_profile(role=user.role, is_superuser=user.is_superuser)
        policies = await load_active_policies(db)
        approval_store = SQLAlchemyApprovalStore(db, owner_id=user.id)
        history_store = SQLAlchemyExecutionHistoryStore(db, owner_id=user.id)
        permission_manager = PermissionManager(approval_store=approval_store, policies=policies)

        tool_def = self._terminal_tool.definition
        required_level = self._terminal_tool.resolve_required_level(action, arguments)
        resource = self._terminal_tool.resolve_resource(action, arguments)

        evaluation = await permission_manager.evaluate(
            actor=principal,
            tool_def=tool_def,
            action=action,
            arguments=arguments,
            resource=resource,
            required_level=required_level,
            policies=policies,
        )

        invocation_id = f"term_{uuid.uuid4().hex}"
        sanitized_args = redact_secrets(arguments)
        started_at = utc_now()

        if evaluation.outcome == PermissionOutcome.DENY:
            safe_reason = str(redact_secrets(evaluation.reason))
            await history_store.record_start(
                ToolExecutionRecord(
                    invocation_id=invocation_id,
                    calling_agent=principal.agent_id,
                    tool_id="terminal",
                    action=action,
                    sanitized_input=sanitized_args if isinstance(sanitized_args, dict) else {},
                    started_at=started_at,
                    ended_at=started_at,
                    duration_ms=0,
                    exit_code=1,
                    error=safe_reason,
                    permission_level=evaluation.required_level,
                    permission_decision=PermissionOutcome.DENY,
                    status="denied",
                    project_id=project_id,
                )
            )
            await record_audit_log(
                db,
                action=f"terminal.{action}",
                resource=evaluation.resource,
                actor_id=principal.agent_id,
                decision="deny",
                user_id=user.id,
                details=redact_secrets(
                    {
                        "invocation_id": invocation_id,
                        "action": action,
                        "arguments": sanitized_args,
                        "reason": safe_reason,
                    }
                ),
            )
            raise ToolPermissionDeniedError(
                safe_reason,
                tool_id="terminal",
                action=action,
                agent_id=principal.agent_id,
            )

        if evaluation.outcome == PermissionOutcome.REQUIRE_APPROVAL:
            await history_store.record_start(
                ToolExecutionRecord(
                    invocation_id=invocation_id,
                    calling_agent=principal.agent_id,
                    tool_id="terminal",
                    action=action,
                    sanitized_input=sanitized_args if isinstance(sanitized_args, dict) else {},
                    started_at=started_at,
                    permission_level=evaluation.required_level,
                    permission_decision=PermissionOutcome.REQUIRE_APPROVAL,
                    approval_id=evaluation.approval_id,
                    status="waiting_approval",
                    project_id=project_id,
                )
            )
            await record_audit_log(
                db,
                action=f"terminal.{action}",
                resource=evaluation.resource,
                actor_id=principal.agent_id,
                decision="require_approval",
                user_id=user.id,
                details=redact_secrets(
                    {
                        "invocation_id": invocation_id,
                        "approval_id": evaluation.approval_id,
                        "action": action,
                        "arguments": sanitized_args,
                        "reason": evaluation.reason,
                    }
                ),
            )
            raise ToolApprovalRequiredError(
                approval_id=evaluation.approval_id or "",
                tool_id="terminal",
                action=action,
                resource=evaluation.resource,
                reason=evaluation.reason,
                arguments_hash=evaluation.arguments_hash,
            )

        await history_store.record_start(
            ToolExecutionRecord(
                invocation_id=invocation_id,
                calling_agent=principal.agent_id,
                tool_id="terminal",
                action=action,
                sanitized_input=sanitized_args if isinstance(sanitized_args, dict) else {},
                started_at=started_at,
                permission_level=evaluation.required_level,
                permission_decision=PermissionOutcome.ALLOW,
                approval_id=evaluation.approval_id,
                status="running",
                project_id=project_id,
            )
        )
        return invocation_id, history_store, principal.agent_id

    async def create_session(
        self,
        db: AsyncSession,
        *,
        user: User,
        project_id: str = "default",
        cols: int = 80,
        rows: int = 24,
        timeout_seconds: int | None = None,
        session_id: str | None = None,
    ) -> ManagedTerminalSession:
        """Create and authorize a new Docker-sandboxed terminal session."""
        safe_session_id = (
            validate_terminal_session_id(session_id)
            if session_id is not None
            else f"term-{uuid.uuid4().hex[:12]}"
        )
        safe_project_id, workspace_path = resolve_project_workspace(
            self._sandbox_manager.workspaces_root,
            project_id,
            ensure_dir=False,
        )

        async with self._lock:
            existing = self._sessions.get(safe_session_id)
            if existing is not None:
                if existing.owner_id != user.id:
                    raise TerminalOwnershipError()
                return existing
            return await self._create_session_unlocked(
                db,
                user=user,
                safe_session_id=safe_session_id,
                safe_project_id=safe_project_id,
                workspace_path=workspace_path,
                cols=cols,
                rows=rows,
                timeout_seconds=timeout_seconds,
            )

    async def _create_session_unlocked(
        self,
        db: AsyncSession,
        *,
        user: User,
        safe_session_id: str,
        safe_project_id: str,
        workspace_path: Path,
        cols: int = 80,
        rows: int = 24,
        timeout_seconds: int | None = None,
    ) -> ManagedTerminalSession:
        """Authorize and start a sandbox session while caller holds self._lock."""
        started_perf = time.perf_counter()
        invocation_id, history_store, principal_id = await self._authorize_action(
            db,
            user=user,
            action="open_session",
            arguments={
                "session_id": safe_session_id,
                "project_id": safe_project_id,
                "cols": cols,
                "rows": rows,
                "network_enabled": bool(settings.SANDBOX_NETWORK_ENABLED),
            },
            project_id=safe_project_id,
        )

        config = self._build_sandbox_config(
            project_id=safe_project_id,
            principal_id=principal_id,
            workspace_path=workspace_path,
            timeout_seconds=timeout_seconds,
        )

        try:
            sbx_session = await self._sandbox_manager.create_session(
                config,
                session_id=safe_session_id,
            )
        except SandboxError as exc:
            duration_ms = int((time.perf_counter() - started_perf) * 1000)
            safe_err = str(redact_secrets(str(exc)))
            await history_store.record_completion(
                invocation_id,
                ended_at=utc_now(),
                duration_ms=duration_ms,
                exit_code=1,
                output_reference=None,
                output_summary=None,
                error=safe_err,
                status="failed",
            )
            await record_audit_log(
                db,
                action="terminal.open_session",
                resource=f"terminal:open_session:{safe_session_id}",
                actor_id=principal_id,
                decision="allow",
                user_id=user.id,
                status="failed",
                details=redact_secrets(
                    {
                        "invocation_id": invocation_id,
                        "session_id": safe_session_id,
                        "project_id": safe_project_id,
                        "error_code": exc.code,
                        "error": safe_err,
                    }
                ),
            )
            raise

        duration_ms = int((time.perf_counter() - started_perf) * 1000)
        managed = ManagedTerminalSession(
            session_id=sbx_session.session_id,
            owner_id=user.id,
            principal_id=principal_id,
            project_id=safe_project_id,
            sandbox_id=sbx_session.container_id,
            workspace_path=sbx_session.workspace_host_path,
            cols=cols,
            rows=rows,
            status=sbx_session.state.value,
            workdir=sbx_session.config.container_workdir,
            rootless=sbx_session.rootless,
            created_at=sbx_session.created_at,
            expires_at=sbx_session.expires_at,
        )
        self._sessions[managed.session_id] = managed

        await history_store.record_completion(
            invocation_id,
            ended_at=utc_now(),
            duration_ms=duration_ms,
            exit_code=0,
            output_reference=None,
            output_summary={
                "session_id": managed.session_id,
                "sandbox_id": managed.sandbox_id,
                "project_id": managed.project_id,
            },
            error=None,
            status="completed",
        )
        await record_audit_log(
            db,
            action="terminal.open_session",
            resource=f"terminal:open_session:{managed.session_id}",
            actor_id=principal_id,
            decision="allow",
            user_id=user.id,
            details=redact_secrets(
                {
                    "invocation_id": invocation_id,
                    "session_id": managed.session_id,
                    "sandbox_id": managed.sandbox_id,
                    "project_id": managed.project_id,
                    "rootless": managed.rootless,
                }
            ),
        )
        return managed

    def list_sessions(self, *, owner_id: uuid.UUID) -> list[ManagedTerminalSession]:
        """List active terminal sessions owned by the given user."""
        now = utc_now()
        return [
            sess
            for sess in self._sessions.values()
            if sess.owner_id == owner_id
            and sess.status != "destroyed"
            and sess.expires_at > now
        ]

    def get_session(self, session_id: str) -> ManagedTerminalSession | None:
        return self._sessions.get(session_id)

    async def attach_or_create_for_ws(
        self,
        db: AsyncSession,
        *,
        user: User,
        session_id: str,
        project_id: str = "default",
        cols: int = 80,
        rows: int = 24,
    ) -> ManagedTerminalSession:
        """Attach to an existing user-owned session or create a new sandbox session."""
        safe_session_id = validate_terminal_session_id(session_id)
        safe_project_id, workspace_path = resolve_project_workspace(
            self._sandbox_manager.workspaces_root,
            project_id,
            ensure_dir=False,
        )

        async with self._lock:
            existing = self._sessions.get(safe_session_id)
            if existing is not None:
                if existing.owner_id != user.id:
                    raise TerminalOwnershipError("Session ownership mismatch")
                try:
                    sbx = self._sandbox_manager.get_session(safe_session_id)
                    if sbx.expires_at <= utc_now():
                        self._sessions.pop(safe_session_id, None)
                        with contextlib.suppress(SandboxError):
                            await self._sandbox_manager.destroy_session(safe_session_id)
                    else:
                        existing.expires_at = sbx.expires_at
                        existing.status = sbx.state.value
                        existing.cols = cols
                        existing.rows = rows
                        return existing
                except SandboxSessionNotFoundError:
                    self._sessions.pop(safe_session_id, None)

            return await self._create_session_unlocked(
                db,
                user=user,
                safe_session_id=safe_session_id,
                safe_project_id=safe_project_id,
                workspace_path=workspace_path,
                cols=cols,
                rows=rows,
            )

    async def open_interactive_shell(
        self,
        session_id: str,
        *,
        cols: int = 80,
        rows: int = 24,
    ) -> InteractiveShellSession:
        """Open a fresh interactive shell stream attached to the session's running container."""
        async with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                raise TerminalSessionNotFoundError(session_id)
            prev_shell = session.active_shell
            session.active_shell = None

        if prev_shell is not None and not prev_shell.closed:
            with contextlib.suppress(Exception):
                await prev_shell.terminate(force=True)

        shell = await self._sandbox_manager.open_interactive_shell(
            session_id,
            cols=cols,
            rows=rows,
        )
        async with self._lock:
            current = self._sessions.get(session_id)
            if current is not None:
                current.active_shell = shell
                current.cols = cols
                current.rows = rows
        return shell

    async def detach_shell(
        self,
        session_id: str,
        shell: InteractiveShellSession | None = None,
    ) -> None:
        """Close the matching interactive shell stream without destroying the sandbox container."""
        target_shell: InteractiveShellSession | None = None
        async with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return
            if shell is None:
                target_shell = session.active_shell
                if target_shell is None:
                    return
                session.active_shell = None
            elif session.active_shell is shell:
                target_shell = shell
                session.active_shell = None
            else:
                target_shell = shell

        if target_shell is not None and not target_shell.closed:
            with contextlib.suppress(Exception):
                await target_shell.terminate(force=False)

    async def cleanup_expired_sessions(self, *, now: datetime | None = None) -> int:
        """Clean up expired sandbox sessions and prune stale managed sessions."""
        cleaned = await self._sandbox_manager.cleanup_expired_sessions(now=now)
        current = now or utc_now()
        removed: list[ManagedTerminalSession] = []
        async with self._lock:
            stale_ids: list[str] = []
            for sid, sess in self._sessions.items():
                if sess.status == "destroyed" or current >= sess.expires_at:
                    stale_ids.append(sid)
                    continue
                try:
                    sbx = self._sandbox_manager.get_session(sid)
                    sess.expires_at = sbx.expires_at
                    sess.status = sbx.state.value
                except SandboxSessionNotFoundError:
                    stale_ids.append(sid)
            for sid in stale_ids:
                stale = self._sessions.pop(sid, None)
                if stale is not None:
                    stale.status = "destroyed"
                    removed.append(stale)

        for stale in removed:
            if stale.active_shell is not None:
                active = stale.active_shell
                stale.active_shell = None
                if not active.closed:
                    with contextlib.suppress(Exception):
                        await active.terminate(force=True)

        return max(cleaned, len(removed))

    async def send_input(
        self,
        db: AsyncSession,
        *,
        user: User,
        session_id: str,
        shell: InteractiveShellSession,
        data: str,
    ) -> None:
        """Authorize terminal:send_input and forward interactive stdin to the sandbox shell."""
        session = self._sessions.get(session_id)
        if session is None:
            raise TerminalSessionNotFoundError(session_id)
        if session.owner_id != user.id:
            raise TerminalOwnershipError("Session ownership mismatch")

        started_perf = time.perf_counter()
        invocation_id, history_store, _principal_id = await self._authorize_action(
            db,
            user=user,
            action="send_input",
            arguments={"session_id": session_id, "data": data},
            project_id=session.project_id,
        )
        try:
            await shell.write_stdin(data)
        except SandboxError as exc:
            duration_ms = int((time.perf_counter() - started_perf) * 1000)
            await history_store.record_completion(
                invocation_id,
                ended_at=utc_now(),
                duration_ms=duration_ms,
                exit_code=1,
                output_reference=None,
                output_summary=None,
                error=str(redact_secrets(str(exc))),
                status="failed",
            )
            raise

        duration_ms = int((time.perf_counter() - started_perf) * 1000)
        await history_store.record_completion(
            invocation_id,
            ended_at=utc_now(),
            duration_ms=duration_ms,
            exit_code=0,
            output_reference=None,
            output_summary={"bytes": len(data.encode("utf-8"))},
            error=None,
            status="completed",
        )

    async def exec_in_session(
        self,
        db: AsyncSession,
        *,
        user: User,
        session_id: str,
        command: str,
        timeout_seconds: int | None = None,
    ) -> CommandResult:
        """Authorize and execute a command inside an existing user-owned sandbox session."""
        session = self._sessions.get(session_id)
        if session is None:
            raise TerminalSessionNotFoundError(session_id)
        if session.owner_id != user.id:
            raise TerminalOwnershipError("Session ownership mismatch")

        started_perf = time.perf_counter()
        invocation_id, history_store, principal_id = await self._authorize_action(
            db,
            user=user,
            action="exec",
            arguments={
                "session_id": session_id,
                "command": command,
                "timeout_seconds": timeout_seconds,
                "network_enabled": bool(settings.SANDBOX_NETWORK_ENABLED),
            },
            project_id=session.project_id,
        )

        try:
            result = await self._sandbox_manager.exec_command(
                session_id,
                command,
                timeout_seconds=timeout_seconds,
            )
        except SandboxError as exc:
            duration_ms = int((time.perf_counter() - started_perf) * 1000)
            safe_err = str(redact_secrets(str(exc)))
            await history_store.record_completion(
                invocation_id,
                ended_at=utc_now(),
                duration_ms=duration_ms,
                exit_code=1,
                output_reference=None,
                output_summary=None,
                error=safe_err,
                status="failed",
            )
            await record_audit_log(
                db,
                action="terminal.exec",
                resource=f"terminal:exec:{session_id}",
                actor_id=principal_id,
                decision="allow",
                user_id=user.id,
                status="failed",
                details=redact_secrets(
                    {
                        "invocation_id": invocation_id,
                        "session_id": session_id,
                        "command": command,
                        "error_code": exc.code,
                        "error": safe_err,
                    }
                ),
            )
            raise

        with contextlib.suppress(SandboxSessionNotFoundError):
            sbx = self._sandbox_manager.get_session(session_id)
            session.expires_at = sbx.expires_at

        duration_ms = int((time.perf_counter() - started_perf) * 1000)
        final_status = (
            "timed_out"
            if result.timed_out
            else ("completed" if result.exit_code == 0 else "failed")
        )
        await history_store.record_completion(
            invocation_id,
            ended_at=utc_now(),
            duration_ms=duration_ms,
            exit_code=result.exit_code,
            output_reference=None,
            output_summary={
                "session_id": session_id,
                "exit_code": result.exit_code,
                "timed_out": result.timed_out,
                "stdout": result.stdout,
                "stderr": result.stderr,
            },
            error=None,
            status=final_status,
        )
        await record_audit_log(
            db,
            action="terminal.exec",
            resource=f"terminal:exec:{session_id}",
            actor_id=principal_id,
            decision="allow",
            user_id=user.id,
            details=redact_secrets(
                {
                    "invocation_id": invocation_id,
                    "session_id": session_id,
                    "command": command,
                    "exit_code": result.exit_code,
                    "timed_out": result.timed_out,
                    "duration_ms": result.duration_ms,
                }
            ),
        )
        return result

    async def close_session(
        self,
        db: AsyncSession,
        *,
        user: User,
        session_id: str,
    ) -> None:
        """Authorize, log, terminate shells, and destroy the sandbox container."""
        session = self._sessions.get(session_id)
        if session is None:
            raise TerminalSessionNotFoundError(session_id)
        if session.owner_id != user.id:
            raise TerminalOwnershipError("Session ownership mismatch")

        started_perf = time.perf_counter()
        invocation_id, history_store, principal_id = await self._authorize_action(
            db,
            user=user,
            action="close_session",
            arguments={"session_id": session_id},
            project_id=session.project_id,
        )

        if session.active_shell is not None:
            with contextlib.suppress(Exception):
                await session.active_shell.terminate(force=True)
            session.active_shell = None

        with contextlib.suppress(SandboxSessionNotFoundError):
            await self._sandbox_manager.destroy_session(session_id)

        session.status = "destroyed"
        async with self._lock:
            self._sessions.pop(session_id, None)

        duration_ms = int((time.perf_counter() - started_perf) * 1000)
        await history_store.record_completion(
            invocation_id,
            ended_at=utc_now(),
            duration_ms=duration_ms,
            exit_code=0,
            output_reference=None,
            output_summary={"session_id": session_id, "closed": True},
            error=None,
            status="completed",
        )
        await record_audit_log(
            db,
            action="terminal.close_session",
            resource=f"terminal:close_session:{session_id}",
            actor_id=principal_id,
            decision="allow",
            user_id=user.id,
            details=redact_secrets(
                {
                    "invocation_id": invocation_id,
                    "session_id": session_id,
                    "project_id": session.project_id,
                }
            ),
        )

    async def shutdown(self) -> None:
        """Destroy all tracked terminal sandbox sessions during API shutdown."""
        async with self._lock:
            session_ids = list(self._sessions.keys())
        for sid in session_ids:
            session = self._sessions.pop(sid, None)
            if session is not None and session.active_shell is not None:
                with contextlib.suppress(Exception):
                    await session.active_shell.terminate(force=True)
            with contextlib.suppress(SandboxError):
                await self._sandbox_manager.destroy_session(sid)


terminal_session_manager = TerminalSessionManager()
