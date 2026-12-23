"""Nexus OS — Projects & Tasks Router (DB-backed)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from auth.dependencies import AuthContext, get_current_auth
    from database import get_db
    from schemas.common import DeleteResponse
    from schemas.projects import (
        ProjectCreate,
        ProjectResponse,
        ProjectUpdate,
        TaskCreate,
        TaskResponse,
        TaskUpdate,
    )
    from services.projects import (
        create_project,
        create_task,
        delete_project,
        get_project,
        list_project_tasks,
        list_projects,
        update_project,
        update_task,
    )
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, get_current_auth
    from apps.api.database import get_db
    from apps.api.schemas.common import DeleteResponse
    from apps.api.schemas.projects import (
        ProjectCreate,
        ProjectResponse,
        ProjectUpdate,
        TaskCreate,
        TaskResponse,
        TaskUpdate,
    )
    from apps.api.services.projects import (
        create_project,
        create_task,
        delete_project,
        get_project,
        list_project_tasks,
        list_projects,
        update_project,
        update_task,
    )

router = APIRouter()


@router.get("", response_model=list[ProjectResponse])
@router.get("/", response_model=list[ProjectResponse], include_in_schema=False)
async def get_projects(
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[ProjectResponse]:
    items = await list_projects(db, auth.user)
    return [ProjectResponse(**item) for item in items]


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
@router.post("/", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED, include_in_schema=False)
async def post_project(
    payload: ProjectCreate,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> ProjectResponse:
    created = await create_project(
        db,
        user=auth.user,
        name=payload.name,
        description=payload.description,
        status=payload.status,
        root_path=payload.root_path,
        repository_url=payload.repository_url,
    )
    return ProjectResponse(**created)


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project_by_id(
    project_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> ProjectResponse:
    try:
        proj_uuid = uuid.UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found") from exc

    item = await get_project(db, auth.user, proj_uuid)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return ProjectResponse(**item)


@router.put("/{project_id}", response_model=ProjectResponse)
@router.patch("/{project_id}", response_model=ProjectResponse, include_in_schema=False)
async def put_project(
    project_id: str,
    payload: ProjectUpdate,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> ProjectResponse:
    try:
        proj_uuid = uuid.UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found") from exc

    updated = await update_project(
        db,
        auth.user,
        proj_uuid,
        **payload.model_dump(exclude_unset=True),
    )
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return ProjectResponse(**updated)


@router.delete("/{project_id}", response_model=DeleteResponse)
async def remove_project(
    project_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> DeleteResponse:
    try:
        proj_uuid = uuid.UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found") from exc

    deleted = await delete_project(db, auth.user, proj_uuid)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return DeleteResponse(deleted=True, id=project_id)


@router.get("/{project_id}/tasks", response_model=list[TaskResponse])
async def get_tasks(
    project_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[TaskResponse]:
    try:
        proj_uuid = uuid.UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found") from exc

    tasks = await list_project_tasks(db, auth.user, proj_uuid)
    if tasks is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return [TaskResponse(**t) for t in tasks]


@router.post("/{project_id}/tasks", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
async def post_task(
    project_id: str,
    payload: TaskCreate,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> TaskResponse:
    try:
        proj_uuid = uuid.UUID(project_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found") from exc

    created = await create_task(
        db,
        user=auth.user,
        project_id=proj_uuid,
        title=payload.title,
        description=payload.description,
        status=payload.status,
        assigned_agent_id=payload.assigned_agent_id,
        input_payload=payload.input_payload,
    )
    if created is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return TaskResponse(**created)


@router.put("/tasks/{task_id}", response_model=TaskResponse)
@router.patch("/tasks/{task_id}", response_model=TaskResponse, include_in_schema=False)
async def put_task(
    task_id: str,
    payload: TaskUpdate,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> TaskResponse:
    try:
        task_uuid = uuid.UUID(task_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found") from exc

    updated = await update_task(
        db,
        user=auth.user,
        task_id=task_uuid,
        **payload.model_dump(exclude_unset=True),
    )
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return TaskResponse(**updated)
