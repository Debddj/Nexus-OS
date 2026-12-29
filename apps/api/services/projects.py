"""Nexus OS — Database-backed projects and tasks service."""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from database.models import Agent, Project, Task, User, utc_now
    from services import memory as memory_service
    from services.audit import record_audit_log
    from services.events import event_bus
except ImportError:  # pragma: no cover
    from apps.api.database.models import Agent, Project, Task, User, utc_now
    from apps.api.services import memory as memory_service
    from apps.api.services.audit import record_audit_log
    from apps.api.services.events import event_bus

_TERMINAL_TASK_STATUSES = frozenset({"completed", "failed", "blocked", "cancelled", "done", "success"})
_TASK_PASSTHROUGH_KEYS = (
    "steps",
    "instructions",
    "workflow",
    "verified",
    "tests_passed",
    "verification_status",
    "verification",
    "verification_evidence",
    "test_evidence",
    "error",
    "last_error",
    "files_changed",
    "decisions",
    "known_problems",
)


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "project"
    return f"{base[:96]}-{uuid4().hex[:6]}"


async def _resolve_agent_uuid(db: AsyncSession, agent_ref: str | None) -> uuid.UUID | None:
    if not agent_ref:
        return None
    try:
        parsed = uuid.UUID(agent_ref)
        res = await db.execute(select(Agent.id).where(Agent.id == parsed))
        return res.scalar_one_or_none()
    except ValueError:
        res = await db.execute(select(Agent.id).where(Agent.slug == agent_ref))
        return res.scalar_one_or_none()


def serialize_project(project: Project, task_count: int = 0) -> dict[str, Any]:
    return {
        "id": str(project.id),
        "name": project.name,
        "description": project.description,
        "status": project.status,
        "root_path": project.root_path,
        "repository_url": project.repository_url,
        "task_count": task_count,
        "created_at": project.created_at,
        "updated_at": project.updated_at,
    }


def serialize_task(task: Task) -> dict[str, Any]:
    return {
        "id": str(task.id),
        "project_id": str(task.project_id) if task.project_id else None,
        "title": task.title,
        "description": task.description,
        "status": task.status,
        "assigned_agent_id": str(task.assigned_agent_id) if task.assigned_agent_id else None,
        "input_payload": task.input_payload,
        "output_payload": task.output_payload,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
    }


async def list_projects(db: AsyncSession, user: User) -> list[dict[str, Any]]:
    count_subq = (
        select(Task.project_id, func.count(Task.id).label("task_count"))
        .group_by(Task.project_id)
        .subquery()
    )
    stmt = (
        select(Project, func.coalesce(count_subq.c.task_count, 0))
        .outerjoin(count_subq, Project.id == count_subq.c.project_id)
        .where((Project.owner_id == user.id) | (Project.owner_id.is_(None)))
        .order_by(Project.created_at.desc())
    )
    rows = (await db.execute(stmt)).all()
    return [serialize_project(project, int(cnt)) for project, cnt in rows]


async def create_project(
    db: AsyncSession,
    *,
    user: User,
    name: str,
    description: str | None = None,
    status: str = "active",
    root_path: str | None = None,
    repository_url: str | None = None,
) -> dict[str, Any]:
    project = Project(
        owner_id=user.id,
        name=name,
        slug=_slugify(name),
        description=description,
        status=status,
        root_path=root_path,
        repository_url=repository_url,
        scope="workspace",
    )
    db.add(project)
    await db.flush()
    await record_audit_log(
        db,
        action="project.create",
        resource=f"project:{project.id}",
        actor_id=str(user.id),
        user_id=user.id,
        details={"name": project.name},
    )
    data = serialize_project(project, 0)
    await event_bus.emit("project.created", payload={"project_id": data["id"], "name": project.name})
    await _try_sync_project_knowledge(db, owner_id=str(user.id), project_id=str(project.id))
    return data


async def get_project(db: AsyncSession, user: User, project_id: uuid.UUID) -> dict[str, Any] | None:
    stmt = select(Project).where(
        Project.id == project_id,
        (Project.owner_id == user.id) | (Project.owner_id.is_(None)),
    )
    project = (await db.execute(stmt)).scalar_one_or_none()
    if project is None:
        return None
    cnt_res = await db.execute(select(func.count(Task.id)).where(Task.project_id == project.id))
    return serialize_project(project, int(cnt_res.scalar_one()))


async def update_project(
    db: AsyncSession,
    user: User,
    project_id: uuid.UUID,
    **fields: Any,
) -> dict[str, Any] | None:
    stmt = select(Project).where(
        Project.id == project_id,
        (Project.owner_id == user.id) | (Project.owner_id.is_(None)),
    )
    project = (await db.execute(stmt)).scalar_one_or_none()
    if project is None:
        return None
    for key, val in fields.items():
        if val is not None and hasattr(project, key):
            setattr(project, key, val)
    project.updated_at = utc_now()
    await db.flush()
    cnt_res = await db.execute(select(func.count(Task.id)).where(Task.project_id == project.id))
    data = serialize_project(project, int(cnt_res.scalar_one()))
    await event_bus.emit("project.updated", payload={"project_id": data["id"], "status": project.status})
    await _try_sync_project_knowledge(db, owner_id=str(user.id), project_id=str(project.id))
    return data


async def delete_project(db: AsyncSession, user: User, project_id: uuid.UUID) -> bool:
    stmt = select(Project).where(
        Project.id == project_id,
        (Project.owner_id == user.id) | (Project.owner_id.is_(None)),
    )
    project = (await db.execute(stmt)).scalar_one_or_none()
    if project is None:
        return False
    await db.delete(project)
    await db.flush()
    await record_audit_log(
        db,
        action="project.delete",
        resource=f"project:{project_id}",
        actor_id=str(user.id),
        user_id=user.id,
    )
    await event_bus.emit("project.deleted", payload={"project_id": str(project_id)})
    return True


async def list_project_tasks(db: AsyncSession, user: User, project_id: uuid.UUID) -> list[dict[str, Any]] | None:
    proj = await get_project(db, user, project_id)
    if proj is None:
        return None
    stmt = select(Task).where(Task.project_id == project_id).order_by(Task.created_at.desc())
    tasks = (await db.execute(stmt)).scalars().all()
    return [serialize_task(t) for t in tasks]


async def create_task(
    db: AsyncSession,
    *,
    user: User,
    project_id: uuid.UUID,
    title: str,
    description: str | None = None,
    status: str = "queued",
    assigned_agent_id: str | None = None,
    input_payload: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    proj = await get_project(db, user, project_id)
    if proj is None:
        return None
    agent_uuid = await _resolve_agent_uuid(db, assigned_agent_id)
    task = Task(
        owner_id=user.id,
        project_id=project_id,
        assigned_agent_id=agent_uuid,
        title=title,
        description=description,
        status=status,
        input_payload=input_payload or {},
        scope="project",
    )
    db.add(task)
    await db.flush()
    data = serialize_task(task)
    await event_bus.emit(
        "task.created",
        task_id=data["id"],
        agent_id=assigned_agent_id,
        payload={"project_id": str(project_id), "title": task.title, "status": task.status},
    )
    return data


async def update_task(
    db: AsyncSession,
    *,
    user: User,
    task_id: uuid.UUID,
    title: str | None = None,
    description: str | None = None,
    status: str | None = None,
    assigned_agent_id: str | None = None,
    output_payload: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    stmt = select(Task).where(
        Task.id == task_id,
        (Task.owner_id == user.id) | (Task.owner_id.is_(None)),
    )
    task = (await db.execute(stmt)).scalar_one_or_none()
    if task is None:
        return None

    previous_status = task.status
    if title is not None:
        task.title = title
    if description is not None:
        task.description = description
    if status is not None:
        task.status = status
    if assigned_agent_id is not None:
        task.assigned_agent_id = await _resolve_agent_uuid(db, assigned_agent_id)
    if output_payload is not None:
        task.output_payload = output_payload
    task.updated_at = utc_now()
    await db.flush()

    data = serialize_task(task)
    await event_bus.emit(
        "task.updated",
        task_id=data["id"],
        payload={"project_id": data["project_id"], "title": task.title, "status": task.status},
    )

    normalized_status = str(task.status or "").lower()
    if normalized_status in _TERMINAL_TASK_STATUSES and (
        normalized_status != str(previous_status or "").lower()
        or output_payload is not None
    ):
        task_payload: dict[str, Any] = {
            **data,
            "task_id": data["id"],
            "title": task.title,
            "description": task.description,
            "status": task.status,
            "output": task.output_payload,
            "output_payload": task.output_payload,
        }
        if isinstance(task.output_payload, Mapping):
            for key in _TASK_PASSTHROUGH_KEYS:
                if key in task.output_payload and key not in task_payload:
                    task_payload[key] = task.output_payload[key]
        try:
            await memory_service.extract_task_memories(
                db,
                owner_id=str(task.owner_id or user.id),
                task=task_payload,
                project_id=str(task.project_id) if task.project_id else None,
            )
        except Exception:  # pragma: no cover - memory extraction must never break tasks
            pass
    return data


async def _try_sync_project_knowledge(
    db: AsyncSession, *, owner_id: str, project_id: str
) -> dict[str, Any] | None:
    """Best-effort sync of an existing Project Knowledge Index snapshot into memory."""
    try:
        return await memory_service.ingest_project_knowledge(
            db, owner_id=owner_id, project_id=project_id
        )
    except Exception:  # pragma: no cover - no snapshot or transient sync failure
        return None
