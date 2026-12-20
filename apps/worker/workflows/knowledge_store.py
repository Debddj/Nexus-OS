"""Nexus OS — Persistent storage contracts for Project Knowledge snapshots.

Snapshots are persisted as one JSON document per project so a worker restart
does not lose the index. The store is a protocol so a PostgreSQL/pgvector
implementation can replace the JSON store without touching indexing logic.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

KNOWLEDGE_SCHEMA_VERSION = 2

_SAFE_PROJECT_ID = re.compile(r"^[A-Za-z0-9_.-]+$")


class FileKnowledge(BaseModel):
    """Per-file facts used to update aggregates incrementally."""

    model_config = ConfigDict(extra="forbid")

    hash: str
    symbols: list[str] = Field(default_factory=list)
    imports: list[str] = Field(default_factory=list)
    routes: list[dict[str, str]] = Field(default_factory=list)
    tables: list[str] = Field(default_factory=list)
    is_doc: bool = False
    is_architecture_doc: bool = False


class ProjectKnowledgeSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = KNOWLEDGE_SCHEMA_VERSION
    project_id: str
    root_path: str
    indexed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    source_commit: str | None = None
    fingerprint: str = ""
    file_hashes: dict[str, str] = Field(default_factory=dict)
    file_facts: dict[str, FileKnowledge] = Field(default_factory=dict)
    repository_tree: list[str] = Field(default_factory=list)
    file_index: list[str] = Field(default_factory=list)
    symbol_index: dict[str, list[str]] = Field(default_factory=dict)
    dependency_graph: dict[str, list[str]] = Field(default_factory=dict)
    dependencies: dict[str, list[str]] = Field(default_factory=dict)
    architecture_map: list[str] = Field(default_factory=list)
    api_map: list[dict[str, str]] = Field(default_factory=list)
    database_schema: list[str] = Field(default_factory=list)
    git_history: list[str] = Field(default_factory=list)
    project_documentation: list[str] = Field(default_factory=list)
    changed_files: list[str] = Field(default_factory=list)
    removed_files: list[str] = Field(default_factory=list)


class ProjectKnowledgeStore(Protocol):
    def save(self, snapshot: ProjectKnowledgeSnapshot) -> None: ...

    def load(self, project_id: str) -> ProjectKnowledgeSnapshot | None: ...

    def list_project_ids(self) -> list[str]: ...

    def delete(self, project_id: str) -> None: ...


class InMemoryProjectKnowledgeStore:
    """Volatile store useful for unit tests."""

    def __init__(self) -> None:
        self._snapshots: dict[str, ProjectKnowledgeSnapshot] = {}

    def save(self, snapshot: ProjectKnowledgeSnapshot) -> None:
        self._snapshots[snapshot.project_id] = snapshot

    def load(self, project_id: str) -> ProjectKnowledgeSnapshot | None:
        return self._snapshots.get(project_id)

    def list_project_ids(self) -> list[str]:
        return sorted(self._snapshots)

    def delete(self, project_id: str) -> None:
        self._snapshots.pop(project_id, None)


class JsonProjectKnowledgeStore:
    """Durable JSON-per-project store with atomic replacement writes."""

    def __init__(self, base_dir: Path | str) -> None:
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _validate_project_id(project_id: str) -> str:
        if not _SAFE_PROJECT_ID.match(project_id):
            raise ValueError(f"Invalid project_id for knowledge store: {project_id!r}")
        return project_id

    def _path(self, project_id: str) -> Path:
        return self.base_dir / f"{self._validate_project_id(project_id)}.json"

    def save(self, snapshot: ProjectKnowledgeSnapshot) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        target = self._path(snapshot.project_id)
        payload = snapshot.model_dump(mode="json")
        fd, tmp_name = tempfile.mkstemp(dir=str(self.base_dir), prefix=".tmp-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, target)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)

    def load(self, project_id: str) -> ProjectKnowledgeSnapshot | None:
        path = self._path(project_id)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return ProjectKnowledgeSnapshot.model_validate(data)
        except (OSError, ValueError):
            return None

    def list_project_ids(self) -> list[str]:
        if not self.base_dir.exists():
            return []
        return sorted(
            p.stem
            for p in self.base_dir.glob("*.json")
            if not p.name.startswith(".tmp-")
        )

    def delete(self, project_id: str) -> None:
        path = self._path(project_id)
        if path.exists():
            path.unlink()
