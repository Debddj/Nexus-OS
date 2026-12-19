"""Nexus OS — Artifact Lifecycle, Archives, Versions, and Previews (Phase 5.5 Stage 8)."""

from __future__ import annotations

import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class ArtifactRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact_id: str = Field(default_factory=lambda: f"art_{uuid4().hex[:10]}")
    project_name: str
    workspace_path: str
    version: int = 1
    archive_path: str | None = None
    indexed_files: list[str] = Field(default_factory=list)
    preview_status: str = "ready"
    preview_url: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ProjectArtifactManager:
    """Indexes generated project workspaces, creates zip archives, and tracks versions."""

    def __init__(self, exports_root: Path) -> None:
        self.exports_root = exports_root.resolve()
        self.exports_root.mkdir(parents=True, exist_ok=True)
        self._versions: dict[str, list[ArtifactRecord]] = {}

    def register_and_archive(
        self,
        *,
        project_name: str,
        workspace_path: Path,
        preview_url: str | None = None,
    ) -> ArtifactRecord:
        ws = workspace_path.resolve()
        indexed = [
            p.relative_to(ws).as_posix()
            for p in sorted(ws.rglob("*"))
            if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts
        ]
        prev = self._versions.get(project_name, [])
        version = len(prev) + 1
        safe_name = "".join(c if c.isalnum() or c in "-_" else "-" for c in project_name.lower()).strip("-") or "project"
        archive_path = self.exports_root / f"{safe_name}-v{version}.zip"

        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for rel in indexed:
                zf.write(ws / rel, arcname=rel)

        rec = ArtifactRecord(
            project_name=project_name,
            workspace_path=str(ws),
            version=version,
            archive_path=str(archive_path),
            indexed_files=indexed,
            preview_url=preview_url,
        )
        self._versions.setdefault(project_name, []).append(rec)
        return rec

    def get_versions(self, project_name: str) -> list[ArtifactRecord]:
        return list(self._versions.get(project_name, []))

    def get_by_id(self, artifact_id: str) -> ArtifactRecord | None:
        for recs in self._versions.values():
            for rec in recs:
                if rec.artifact_id == artifact_id:
                    return rec
        return None

    def summary(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for recs in self._versions.values():
            if recs:
                out.append(recs[-1].model_dump(mode="json"))
        return out
