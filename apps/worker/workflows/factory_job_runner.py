"""Nexus OS — Executable software-factory background job handler.

Lives in the worker package so both the API's local queue, a standalone worker
process, and a Celery worker can run the same job payload.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from apps.worker.workflows.artifact_manager import ProjectArtifactManager
from apps.worker.workflows.job_store import BackgroundJob

_ROOT_DIR = Path(__file__).resolve().parents[3]
_DEFAULT_WORKSPACES_ROOT = _ROOT_DIR / "workspaces" / "projects"
_DEFAULT_EXPORTS_ROOT = _ROOT_DIR / "storage" / "exports"


def _workspaces_root() -> Path:
    return Path(os.environ.get("NEXUS_WORKSPACES_ROOT", str(_DEFAULT_WORKSPACES_ROOT))).resolve()


def _exports_root() -> Path:
    return Path(os.environ.get("NEXUS_EXPORTS_ROOT", str(_DEFAULT_EXPORTS_ROOT))).resolve()


async def run_factory_job(job: BackgroundJob) -> dict[str, Any]:
    """Execute one persisted software factory job and archive its artifact."""
    from apps.worker.workflows.software_factory import SoftwareFactoryRunner
    from packages.agent_registry import build_default_registry

    payload = job.payload
    project_name = str(payload.get("project_name") or "Untitled Project")
    request_text = str(payload.get("request") or "")
    pause_for_review = bool(payload.get("pause_for_prd_review", False))
    max_repairs = int(payload.get("max_repairs") or 2)

    ws_root = Path(payload.get("workspaces_root") or _workspaces_root()).resolve()
    workspace = ws_root / f"bg-{job.job_id}"

    result = await SoftwareFactoryRunner(
        registry=build_default_registry(),
        max_repairs=max_repairs,
    ).run(
        project_name=project_name,
        request=request_text,
        workspace_path=workspace,
        pause_for_prd_review=pause_for_review,
    )
    artifact = ProjectArtifactManager(_exports_root()).register_and_archive(
        project_name=project_name,
        workspace_path=workspace,
    )
    return {
        "run_id": result.run_id,
        "status": result.status,
        "artifact_id": artifact.artifact_id,
        "workspace_path": str(workspace),
    }
