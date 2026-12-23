"""Nexus OS — DB-backed Tool Service, Execution History Store, and Approval Store."""

from __future__ import annotations

import asyncio
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from packages.contracts import PermissionOutcome
from packages.sandbox import SandboxManager
from packages.tools import (
    AgentCapabilityProfile,
    ApprovalRecord,
    ApprovalStore,
    BrowserBackend,
    ExecutionHistoryStore,
    GitRunner,
    PermissionEvaluation,
    PermissionLevel,
    PermissionManager,
    PermissionPolicyRule,
    ToolApprovalRequiredError,
    ToolDefinition,
    ToolError,
    ToolExecutionContext,
    ToolExecutionRecord,
    ToolExecutor,
    ToolNotFoundError,
    ToolPermissionDeniedError,
    ToolRegistry,
    ToolResult,
    ToolValidationError,
    create_default_registry,
    human_principal_profile,
    profile_from_agent_record,
    redact_secrets,
)

try:
    from config import settings
    from database.models import (
        Agent,
        Approval,
        Execution,
        PermissionPolicy,
        Project,
        Task,
        ToolExecution,
        User,
        utc_now,
    )
    from services.audit import record_audit_log
    from services.events import event_bus
except ImportError:  # pragma: no cover
    from apps.api.config import settings
    from apps.api.database.models import (
        Agent,
        Approval,
        Execution,
        PermissionPolicy,
        Project,
        Task,
        ToolExecution,
        User,
        utc_now,
    )
    from apps.api.services.audit import record_audit_log
    from apps.api.services.events import event_bus

_PROJECT_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")
_APPROVAL_CONSUME_LOCK = asyncio.Lock()


def _parse_uuid(raw: str | None) -> uuid.UUID | None:
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw))
    except (ValueError, TypeError):
        return None


def _parse_iso_datetime(raw: Any) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw
    if isinstance(raw, str) and raw.strip():
        normalized = raw.strip()
        if normalized.endswith("Z"):
            normalized = normalized[:-1] + "+00:00"
        try:
            return datetime.fromisoformat(normalized)
        except ValueError:
            return None
    return None


async def _resolve_existing_uuid(
    db: AsyncSession,
    model: type[Any],
    raw_id: str | None,
) -> uuid.UUID | None:
    parsed = _parse_uuid(raw_id)
    if parsed is None:
        return None
    exists = (await db.execute(select(model.id).where(model.id == parsed))).scalar_one_or_none()
    return exists


async def _resolve_project_uuid(db: AsyncSession, project_ref: str | None) -> uuid.UUID | None:
    if not project_ref:
        return None
    parsed = _parse_uuid(project_ref)
    if parsed is not None:
        return (await db.execute(select(Project.id).where(Project.id == parsed))).scalar_one_or_none()
    return (
        await db.execute(select(Project.id).where(Project.slug == project_ref))
    ).scalar_one_or_none()


def validate_project_id(project_id: str | None) -> str:
    """Validate project_id slug against traversal and invalid filesystem characters."""
    cleaned = (project_id or "default").strip()
    if not cleaned or ".." in cleaned or not _PROJECT_ID_RE.match(cleaned):
        raise ToolValidationError(
            f"Invalid project_id {project_id!r}: must match ^[a-zA-Z0-9][a-zA-Z0-9._-]{{0,127}}$"
        )
    return cleaned


def resolve_project_workspace(
    workspaces_root: Path | str,
    project_id: str | None,
    *,
    ensure_dir: bool = True,
) -> tuple[str, Path]:
    """Resolve and optionally create a project workspace directory inside workspaces_root."""
    safe_project_id = validate_project_id(project_id)
    root = Path(workspaces_root).resolve()
    workspace_path = (root / safe_project_id).resolve()
    if workspace_path == root or root not in workspace_path.parents:
        raise ToolValidationError(
            f"Workspace path for project {project_id!r} escapes workspaces root"
        )
    if ensure_dir:
        workspace_path.mkdir(parents=True, exist_ok=True)
    return safe_project_id, workspace_path


def _to_execution_record(row: ToolExecution) -> ToolExecutionRecord:
    return ToolExecutionRecord(
        invocation_id=row.invocation_id,
        calling_agent=row.agent_id,
        tool_id=row.tool_id,
        action=row.action,
        sanitized_input=dict(row.sanitized_input or {}),
        started_at=row.started_at or row.created_at,
        ended_at=row.completed_at,
        duration_ms=row.duration_ms,
        output_reference=row.output_reference,
        output_summary=dict(row.output_summary) if row.output_summary is not None else None,
        exit_code=row.exit_code,
        error=row.error_message,
        permission_level=PermissionLevel(row.permission_level),
        permission_decision=PermissionOutcome(row.permission_decision),
        approval_id=str(row.approval_id) if row.approval_id else None,
        status=row.status,
        project_id=str(row.project_id) if row.project_id else None,
        task_id=str(row.task_id) if row.task_id else None,
        execution_id=str(row.execution_id) if row.execution_id else None,
    )


class SQLAlchemyExecutionHistoryStore:
    """PostgreSQL/SQLite ExecutionHistoryStore persisting redacted ToolExecution rows."""

    def __init__(self, db: AsyncSession, *, owner_id: uuid.UUID | None = None) -> None:
        self.db = db
        self.owner_id = owner_id

    async def record_start(self, record: ToolExecutionRecord) -> ToolExecutionRecord:
        sanitized_input = redact_secrets(record.sanitized_input)
        sanitized_output = (
            redact_secrets(record.output_summary) if record.output_summary is not None else None
        )
        sanitized_error = redact_secrets(record.error) if record.error is not None else None

        project_uuid = await _resolve_project_uuid(self.db, record.project_id)
        task_uuid = await _resolve_existing_uuid(self.db, Task, record.task_id)
        exec_uuid = await _resolve_existing_uuid(self.db, Execution, record.execution_id)
        approval_uuid = await _resolve_existing_uuid(self.db, Approval, record.approval_id)

        row = ToolExecution(
            owner_id=self.owner_id,
            task_id=task_uuid,
            execution_id=exec_uuid,
            project_id=project_uuid,
            approval_id=approval_uuid,
            invocation_id=record.invocation_id,
            agent_id=record.calling_agent,
            tool_id=record.tool_id,
            action=record.action,
            sanitized_input=sanitized_input if isinstance(sanitized_input, dict) else {},
            output_summary=sanitized_output if isinstance(sanitized_output, dict) else None,
            output_reference=record.output_reference,
            exit_code=record.exit_code,
            error_message=str(sanitized_error) if sanitized_error is not None else None,
            permission_level=record.permission_level.value,
            permission_decision=record.permission_decision.value,
            started_at=record.started_at,
            completed_at=record.ended_at,
            duration_ms=record.duration_ms,
            status=record.status,
            scope="execution",
        )
        self.db.add(row)
        await self.db.flush()
        return _to_execution_record(row)

    async def record_completion(
        self,
        invocation_id: str,
        *,
        ended_at: datetime,
        duration_ms: int,
        exit_code: int | None,
        output_reference: str | None,
        output_summary: dict[str, Any] | None,
        error: str | None,
        status: str,
    ) -> ToolExecutionRecord | None:
        row = (
            await self.db.execute(
                select(ToolExecution).where(ToolExecution.invocation_id == invocation_id)
            )
        ).scalar_one_or_none()
        if row is None:
            return None

        sanitized_output = redact_secrets(output_summary) if output_summary is not None else None
        sanitized_error = redact_secrets(error) if error is not None else None

        row.completed_at = ended_at
        row.duration_ms = duration_ms
        row.exit_code = exit_code
        row.output_reference = output_reference
        row.output_summary = sanitized_output if isinstance(sanitized_output, dict) else None
        row.error_message = str(sanitized_error) if sanitized_error is not None else None
        row.status = status
        await self.db.flush()
        return _to_execution_record(row)

    async def get_record(self, invocation_id: str) -> ToolExecutionRecord | None:
        row = (
            await self.db.execute(
                select(ToolExecution).where(ToolExecution.invocation_id == invocation_id)
            )
        ).scalar_one_or_none()
        return _to_execution_record(row) if row is not None else None

    async def list_records(
        self,
        *,
        agent_id: str | None = None,
        tool_id: str | None = None,
        status: str | None = None,
        limit: int = 100,
        owner_id: uuid.UUID | None = None,
    ) -> list[ToolExecutionRecord]:
        stmt = select(ToolExecution).order_by(ToolExecution.created_at.desc())
        effective_owner_id = owner_id if owner_id is not None else self.owner_id
        if effective_owner_id is not None:
            stmt = stmt.where(ToolExecution.owner_id == effective_owner_id)
        if agent_id:
            stmt = stmt.where(ToolExecution.agent_id == agent_id)
        if tool_id:
            stmt = stmt.where(ToolExecution.tool_id == tool_id)
        if status:
            stmt = stmt.where(ToolExecution.status == status)
        stmt = stmt.limit(max(1, min(limit, 500)))
        rows = (await self.db.execute(stmt)).scalars().all()
        return [_to_execution_record(row) for row in rows]


def _approval_row_to_record(row: Approval) -> ApprovalRecord:
    payload = dict(row.payload or {})
    action = str(payload.get("action") or "")
    tool_id = str(payload.get("tool_id") or "")
    if not action and ":" in row.action:
        tool_id_part, action_part = row.action.split(":", 1)
        tool_id = tool_id or tool_id_part
        action = action_part

    status_val = (
        row.status
        if row.status in {"pending", "approved", "rejected", "expired"}
        else "pending"
    )
    return ApprovalRecord(
        approval_id=str(row.id),
        agent_id=str(payload.get("agent_id") or ""),
        tool_id=tool_id,
        action=action or row.action,
        resource=str(payload.get("resource") or row.resource),
        arguments_hash=str(payload.get("arguments_hash") or ""),
        sanitized_input=dict(payload.get("sanitized_input") or {}),
        reason=row.reason or "",
        status=status_val,  # type: ignore[arg-type]
        created_at=row.created_at,
        expires_at=row.expires_at,
        decided_at=row.decided_at,
        consumed_at=_parse_iso_datetime(payload.get("consumed_at")),
    )


class SQLAlchemyApprovalStore:
    """DB-backed ApprovalStore enforcing single-use atomic approval consumption."""

    def __init__(
        self,
        db: AsyncSession,
        *,
        owner_id: uuid.UUID | None = None,
        task_id: str | None = None,
    ) -> None:
        self.db = db
        self.owner_id = owner_id
        self.task_id = task_id

    async def get(self, approval_id: str) -> ApprovalRecord | None:
        app_uuid = _parse_uuid(approval_id)
        if app_uuid is None:
            return None
        row = (
            await self.db.execute(select(Approval).where(Approval.id == app_uuid))
        ).scalar_one_or_none()
        return _approval_row_to_record(row) if row is not None else None

    async def create_pending(
        self,
        *,
        agent_id: str,
        tool_id: str,
        action: str,
        resource: str,
        arguments_hash: str,
        sanitized_input: dict[str, Any],
        reason: str,
        expires_at: datetime | None = None,
    ) -> ApprovalRecord:
        task_uuid = await _resolve_existing_uuid(self.db, Task, self.task_id)
        clean_input = redact_secrets(sanitized_input)
        payload = {
            "agent_id": agent_id,
            "tool_id": tool_id,
            "action": action,
            "resource": resource,
            "arguments_hash": arguments_hash,
            "sanitized_input": clean_input if isinstance(clean_input, dict) else {},
            "consumed_at": None,
        }
        row = Approval(
            owner_id=self.owner_id,
            task_id=task_uuid,
            action=f"{tool_id}:{action}",
            resource=resource,
            reason=reason,
            payload=payload,
            expires_at=expires_at,
            status="pending",
            scope="security",
        )
        self.db.add(row)
        await self.db.flush()
        return _approval_row_to_record(row)

    async def consume(self, approval_id: str) -> ApprovalRecord | None:
        app_uuid = _parse_uuid(approval_id)
        if app_uuid is None:
            return None

        async with _APPROVAL_CONSUME_LOCK:
            stmt = select(Approval).where(Approval.id == app_uuid)
            bind = self.db.get_bind()
            if bind is not None and bind.dialect.name != "sqlite":
                stmt = stmt.with_for_update()

            row = (await self.db.execute(stmt)).scalar_one_or_none()
            if row is None or row.status != "approved":
                return None

            payload = dict(row.payload or {})
            if payload.get("consumed_at") is not None:
                return None

            now = utc_now()
            if row.expires_at is not None and row.expires_at <= now:
                await self.db.execute(
                    update(Approval)
                    .where(Approval.id == app_uuid, Approval.status == "approved")
                    .values(status="expired", updated_at=now)
                )
                await self.db.flush()
                await self.db.refresh(row)
                return None

            new_payload = {**payload, "consumed_at": now.isoformat()}
            upd = (
                update(Approval)
                .where(
                    Approval.id == app_uuid,
                    Approval.status == "approved",
                    Approval.payload["consumed_at"].as_string().is_(None),
                    or_(Approval.expires_at.is_(None), Approval.expires_at > now),
                )
                .values(payload=new_payload, updated_at=now)
            )
            res = await self.db.execute(upd)
            if res.rowcount != 1:
                return None
            await self.db.flush()
            await self.db.refresh(row)
            return _approval_row_to_record(row)


# Keep protocol conformance explicit for type checkers.
_HISTORY_STORE_PROTO: type[ExecutionHistoryStore] = SQLAlchemyExecutionHistoryStore
_APPROVAL_STORE_PROTO: type[ApprovalStore] = SQLAlchemyApprovalStore


async def resolve_actor_profile(
    db: AsyncSession,
    *,
    user: User,
    agent_id: str | None,
) -> AgentCapabilityProfile | None:
    """Resolve an AgentCapabilityProfile from DB Agent rows or authenticated human principal."""
    human_profile = human_principal_profile(role=user.role, is_superuser=user.is_superuser)
    cleaned_agent_id = (agent_id or "").strip()
    if not cleaned_agent_id or cleaned_agent_id == human_profile.agent_id:
        return human_profile

    if not user.is_superuser and (user.role or "").lower().strip() != "owner":
        raise ToolPermissionDeniedError(
            f"User role '{user.role}' cannot invoke tools as agent '{cleaned_agent_id}'.",
            agent_id=cleaned_agent_id,
        )

    stmt = select(Agent).where(Agent.slug == cleaned_agent_id)
    parsed_uuid = _parse_uuid(cleaned_agent_id)
    if parsed_uuid is not None:
        stmt = select(Agent).where((Agent.slug == cleaned_agent_id) | (Agent.id == parsed_uuid))

    agent_row = (await db.execute(stmt)).scalar_one_or_none()
    if agent_row is None:
        return None
    return profile_from_agent_record(agent_row)


class _WorkspaceEnsuringPermissionManager(PermissionManager):
    """PermissionManager wrapper creating workspace directory only after ALLOW."""

    def __init__(self, *, workspace_root: Path, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._workspace_root = workspace_root

    async def evaluate(self, *args: Any, **kwargs: Any) -> PermissionEvaluation:
        evaluation = await super().evaluate(*args, **kwargs)
        if evaluation.outcome == PermissionOutcome.ALLOW:
            self._workspace_root.mkdir(parents=True, exist_ok=True)
        return evaluation


async def load_active_policies(db: AsyncSession) -> list[PermissionPolicyRule]:
    """Load active PermissionPolicy rows ordered by priority (lowest first)."""
    stmt = (
        select(PermissionPolicy)
        .where(PermissionPolicy.status == "active")
        .order_by(PermissionPolicy.priority.asc(), PermissionPolicy.created_at.asc())
    )
    rows = (await db.execute(stmt)).scalars().all()
    rules: list[PermissionPolicyRule] = []
    for row in rows:
        try:
            decision = PermissionOutcome(row.decision)
        except ValueError:
            continue
        perm_level: PermissionLevel | None = None
        if row.permission_level:
            try:
                perm_level = PermissionLevel(row.permission_level)
            except ValueError:
                perm_level = None
        rules.append(
            PermissionPolicyRule(
                policy_id=str(row.id),
                actor_pattern=row.actor_pattern,
                tool_id=row.tool_id,
                action_pattern=row.action_pattern,
                permission_level=perm_level,
                decision=decision,
                priority=row.priority,
                conditions=dict(row.conditions or {}),
                status=row.status,
            )
        )
    return rules


def _create_default_sandbox_manager() -> SandboxManager:
    return SandboxManager(workspaces_root=settings.NEXUS_WORKSPACES_ROOT)


shared_sandbox_manager = _create_default_sandbox_manager()


class ToolService:
    """Coordinates ToolRegistry, PermissionManager, SQLAlchemy stores, and AuditLog."""

    def __init__(
        self,
        *,
        sandbox_manager: SandboxManager | None = None,
        git_runner: GitRunner | None = None,
        browser_backend: BrowserBackend | None = None,
    ) -> None:
        self._sandbox_manager = sandbox_manager or shared_sandbox_manager
        self._git_runner = git_runner
        self._browser_backend = browser_backend
        self._registry = self._build_registry()

    @property
    def sandbox_manager(self) -> SandboxManager:
        return self._sandbox_manager

    @property
    def registry(self) -> ToolRegistry:
        return self._registry

    def _build_registry(self) -> ToolRegistry:
        return create_default_registry(
            sandbox_manager=self._sandbox_manager,
            git_runner=self._git_runner,
            browser_backend=self._browser_backend,
            max_download_bytes=settings.BROWSER_MAX_DOWNLOAD_BYTES,
        )

    def configure(
        self,
        *,
        sandbox_manager: SandboxManager | None = None,
        git_runner: GitRunner | None = None,
        browser_backend: BrowserBackend | None = None,
    ) -> None:
        if sandbox_manager is not None:
            self._sandbox_manager = sandbox_manager
        if git_runner is not None:
            self._git_runner = git_runner
        if browser_backend is not None:
            self._browser_backend = browser_backend
        self._registry = self._build_registry()

    def reset(self) -> None:
        self._sandbox_manager = shared_sandbox_manager
        self._git_runner = None
        self._browser_backend = None
        self._registry = self._build_registry()

    def list_definitions(self) -> list[ToolDefinition]:
        return self._registry.list_definitions()

    async def invoke(
        self,
        db: AsyncSession,
        *,
        user: User,
        tool_id: str,
        action: str,
        arguments: dict[str, Any],
        agent_id: str | None = None,
        project_id: str | None = None,
        task_id: str | None = None,
        approval_id: str | None = None,
        timeout_seconds: int | None = None,
    ) -> ToolResult:
        # Ensure tool exists before workspace/policy execution.
        if not self._registry.has(tool_id):
            raise ToolNotFoundError(tool_id)

        safe_project_id, workspace_root = resolve_project_workspace(
            self._sandbox_manager.workspaces_root,
            project_id,
            ensure_dir=False,
        )
        human_profile = human_principal_profile(role=user.role, is_superuser=user.is_superuser)
        actor_label = (agent_id or "").strip() or human_profile.agent_id
        policies = await load_active_policies(db)

        history_store = SQLAlchemyExecutionHistoryStore(db, owner_id=user.id)
        approval_store = SQLAlchemyApprovalStore(db, owner_id=user.id, task_id=task_id)
        permission_manager = _WorkspaceEnsuringPermissionManager(
            workspace_root=workspace_root,
            approval_store=approval_store,
            policies=policies,
        )
        executor = ToolExecutor(
            self._registry,
            permission_manager=permission_manager,
            history_store=history_store,
        )

        context = ToolExecutionContext(
            agent_id=actor_label,
            project_id=safe_project_id,
            workspace_root=workspace_root,
            task_id=task_id,
            approval_id=approval_id,
            timeout_seconds=timeout_seconds,
        )
        sanitized_args = redact_secrets(arguments)

        try:
            actor = await resolve_actor_profile(db, user=user, agent_id=agent_id)
            actor_label = actor.agent_id if actor is not None else actor_label
            context = context.model_copy(update={"agent_id": actor_label})
            result = await executor.invoke(
                tool_id=tool_id,
                action=action,
                arguments=arguments,
                context=context,
                actor=actor,
            )
        except ToolApprovalRequiredError as exc:
            await record_audit_log(
                db,
                action=f"tool.{tool_id}.{action}",
                resource=exc.resource,
                actor_id=actor_label,
                decision="require_approval",
                user_id=user.id,
                details=redact_secrets(
                    {
                        "invocation_id": context.invocation_id,
                        "approval_id": exc.approval_id,
                        "tool_id": tool_id,
                        "action": action,
                        "arguments": sanitized_args,
                        "reason": exc.reason,
                    }
                ),
            )
            await event_bus.emit(
                "approval.requested",
                task_id=task_id,
                agent_id=actor_label,
                payload=redact_secrets(
                    {
                        "approval_id": exc.approval_id,
                        "invocation_id": context.invocation_id,
                        "tool_id": tool_id,
                        "action": action,
                        "resource": exc.resource,
                        "reason": exc.reason,
                    }
                ),
            )
            exc.details["invocation_id"] = context.invocation_id
            raise
        except ToolPermissionDeniedError as exc:
            await record_audit_log(
                db,
                action=f"tool.{tool_id}.{action}",
                resource=f"{tool_id}:{action}",
                actor_id=actor_label,
                decision="deny",
                user_id=user.id,
                details=redact_secrets(
                    {
                        "invocation_id": context.invocation_id,
                        "tool_id": tool_id,
                        "action": action,
                        "arguments": sanitized_args,
                        "reason": str(exc),
                    }
                ),
            )
            await event_bus.emit(
                "tool.permission_denied",
                task_id=task_id,
                agent_id=actor_label,
                payload=redact_secrets(
                    {
                        "invocation_id": context.invocation_id,
                        "tool_id": tool_id,
                        "action": action,
                        "reason": str(exc),
                    }
                ),
            )
            raise
        except ToolError as exc:
            await record_audit_log(
                db,
                action=f"tool.{tool_id}.{action}",
                resource=f"{tool_id}:{action}",
                actor_id=actor_label,
                decision="allow",
                user_id=user.id,
                status="failed",
                details=redact_secrets(
                    {
                        "invocation_id": context.invocation_id,
                        "tool_id": tool_id,
                        "action": action,
                        "arguments": sanitized_args,
                        "error_code": exc.code,
                        "error": str(exc),
                    }
                ),
            )
            raise

        await record_audit_log(
            db,
            action=f"tool.{tool_id}.{action}",
            resource=f"{tool_id}:{action}",
            actor_id=actor_label,
            decision="allow",
            user_id=user.id,
            details=redact_secrets(
                {
                    "invocation_id": result.invocation_id or context.invocation_id,
                    "tool_id": tool_id,
                    "action": action,
                    "arguments": sanitized_args,
                    "exit_code": result.exit_code,
                    "success": result.success,
                    "duration_ms": result.duration_ms,
                }
            ),
        )
        await event_bus.emit(
            "tool.executed",
            task_id=task_id,
            agent_id=actor_label,
            payload=redact_secrets(
                {
                    "invocation_id": result.invocation_id or context.invocation_id,
                    "tool_id": tool_id,
                    "action": action,
                    "success": result.success,
                    "exit_code": result.exit_code,
                    "duration_ms": result.duration_ms,
                }
            ),
        )
        return result


tool_service = ToolService()
