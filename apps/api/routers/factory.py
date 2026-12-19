"""Nexus OS — Phase 5 Software Factory & Agent Registry Router."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from apps.worker.workflows.artifact_manager import ProjectArtifactManager
from apps.worker.workflows.background_jobs import BackgroundJobQueue
from apps.worker.workflows.repo_indexer import RepositoryIndexer

try:
    from auth.dependencies import AuthContext, get_current_auth
    from config import settings
    from database import get_db
    from schemas.factory import (
        AgentRegistryEntryResponse,
        FactoryRunCreateRequest,
        FactoryRunResponse,
    )
    from services.events import event_bus
    from services.factory import (
        approve_prd_and_continue,
        get_factory_registry,
        get_factory_run,
        list_factory_runs,
        start_factory_run,
    )
except ImportError:  # pragma: no cover
    from apps.api.auth.dependencies import AuthContext, get_current_auth
    from apps.api.config import settings
    from apps.api.database import get_db
    from apps.api.schemas.factory import (
        AgentRegistryEntryResponse,
        FactoryRunCreateRequest,
        FactoryRunResponse,
    )
    from apps.api.services.events import event_bus
    from apps.api.services.factory import (
        approve_prd_and_continue,
        get_factory_registry,
        get_factory_run,
        list_factory_runs,
        start_factory_run,
    )

router = APIRouter()
_repo_indexer = RepositoryIndexer()
_exports_root = Path(__file__).resolve().parents[3] / "storage" / "exports"
_artifact_manager = ProjectArtifactManager(_exports_root)


async def _emit_job_event(event_type: str, job) -> None:
    await event_bus.emit(
        f"factory.{event_type}",
        task_id=job.job_id,
        agent_id="ceo_supervisor",
        payload={"job_id": job.job_id, "status": job.status, "error": job.error},
    )


_job_queue = BackgroundJobQueue(event_callback=_emit_job_event)


@router.get("/registry", response_model=list[AgentRegistryEntryResponse])
async def list_registry_agents(
    category: str | None = Query(default=None),
    _auth: AuthContext = Depends(get_current_auth),
) -> list[AgentRegistryEntryResponse]:
    """List dynamically registered management, development, and QA specialist agents."""
    reg = get_factory_registry()
    items = reg.list_by_category(category) if category else reg.list_all()
    return [AgentRegistryEntryResponse(**a.model_dump(mode="json")) for a in items]


@router.get("/registry/{agent_id}", response_model=AgentRegistryEntryResponse)
async def get_registry_agent(
    agent_id: str,
    _auth: AuthContext = Depends(get_current_auth),
) -> AgentRegistryEntryResponse:
    agent = get_factory_registry().get(agent_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Registry agent not found")
    return AgentRegistryEntryResponse(**agent.model_dump(mode="json"))


@router.post("/runs", response_model=FactoryRunResponse)
async def create_factory_run(
    request: FactoryRunCreateRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> FactoryRunResponse | JSONResponse:
    """Launch a complete multi-agent software development factory run."""
    data = await start_factory_run(
        db,
        user=auth.user,
        project_name=request.project_name,
        request=request.request,
        pause_for_prd_review=request.pause_for_prd_review,
        max_repairs=request.max_repairs,
    )
    validated = FactoryRunResponse(**data)
    if validated.status == "awaiting_prd_review":
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=validated.model_dump(mode="json"),
        )
    return validated


@router.get("/runs", response_model=list[FactoryRunResponse])
async def list_runs(
    limit: int = Query(default=50, ge=1, le=200),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> list[FactoryRunResponse]:
    rows = await list_factory_runs(db, user=auth.user, limit=limit)
    return [FactoryRunResponse(**r) for r in rows]


@router.get("/runs/{run_id}", response_model=FactoryRunResponse)
async def get_run(
    run_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> FactoryRunResponse:
    row = await get_factory_run(db, user=auth.user, run_id=run_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Factory run not found")
    return FactoryRunResponse(**row)


@router.post("/runs/{run_id}/approve-prd", response_model=FactoryRunResponse)
async def approve_prd(
    run_id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> FactoryRunResponse:
    """Approve a generated PRD and continue into architecture, development, QA, and delivery."""
    try:
        row = await approve_prd_and_continue(db, user=auth.user, run_id=run_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Factory run not found")
    return FactoryRunResponse(**row)


@router.post("/runs/async", status_code=status.HTTP_202_ACCEPTED)
async def enqueue_factory_run(
    request: FactoryRunCreateRequest,
    auth: AuthContext = Depends(get_current_auth),
) -> dict:
    """Stage 9: enqueue a software factory job out of the API request cycle."""
    from apps.worker.workflows.software_factory import SoftwareFactoryRunner

    async def _run_job(job):
        ws_root = Path(settings.NEXUS_WORKSPACES_ROOT).resolve()
        ws = ws_root / f"bg-{job.job_id}"
        res = await SoftwareFactoryRunner(
            registry=get_factory_registry(),
            max_repairs=request.max_repairs,
        ).run(
            project_name=request.project_name,
            request=request.request,
            workspace_path=ws,
            pause_for_prd_review=request.pause_for_prd_review,
        )
        art = _artifact_manager.register_and_archive(
            project_name=request.project_name,
            workspace_path=ws,
        )
        return {"run_id": res.run_id, "status": res.status, "artifact_id": art.artifact_id}

    job = await _job_queue.enqueue(
        job_type="software_factory",
        payload=request.model_dump(),
        handler=_run_job,
        owner_id=str(auth.user.id),
    )
    return job.model_dump(mode="json")


@router.get("/jobs")
async def list_factory_jobs(auth: AuthContext = Depends(get_current_auth)) -> list[dict]:
    return [j.model_dump(mode="json") for j in _job_queue.list_all(owner_id=str(auth.user.id))]


@router.post("/jobs/{job_id}/cancel")
async def cancel_factory_job(
    job_id: str,
    _auth: AuthContext = Depends(get_current_auth),
) -> dict:
    job = await _job_queue.cancel(job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return job.model_dump(mode="json")


@router.post("/artifacts/archive", status_code=status.HTTP_201_CREATED)
async def archive_run_artifact(
    run_id: str = Query(...),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Stage 8: archive a completed factory workspace into a downloadable versioned zip."""
    row = await get_factory_run(db, user=auth.user, run_id=run_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Factory run not found")
    rec = _artifact_manager.register_and_archive(
        project_name=row["project_name"],
        workspace_path=Path(row["workspace_path"]),
    )
    return rec.model_dump(mode="json")


@router.get("/artifacts/{artifact_id}/download")
async def download_artifact(
    artifact_id: str,
    _auth: AuthContext = Depends(get_current_auth),
):
    rec = _artifact_manager.get_by_id(artifact_id)
    if rec is None or not rec.archive_path or not Path(rec.archive_path).is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Artifact archive not found")
    return FileResponse(
        path=rec.archive_path,
        media_type="application/zip",
        filename=Path(rec.archive_path).name,
    )


@router.post("/repo/scan")
async def scan_repository(
    run_id: str = Query(...),
    auth: AuthContext = Depends(get_current_auth),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Stage 4: run hybrid repository scan on a factory workspace."""
    row = await get_factory_run(db, user=auth.user, run_id=run_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Factory run not found")
    return _repo_indexer.scan(Path(row["workspace_path"]))
