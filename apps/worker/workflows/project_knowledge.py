"""Nexus OS — Project Knowledge Index (Improvement 3).

Maintains a unified project intelligence view across all 9 required facets:
Repository Tree, File Index, Symbol Index, Dependency Graph, Architecture Map,
API Map, Database Schema, Git History, and Project Documentation.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from apps.worker.workflows.repo_indexer import RepositoryIndexer


class ProjectKnowledgeSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str
    root_path: str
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


_ROUTE_RE = re.compile(r"@(?:router|app)\.(get|post|put|patch|delete)\(\s*['\"]([^'\"]+)['\"]", re.I)
_TABLE_RE = re.compile(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-zA-Z0-9_]+)", re.I)


class ProjectKnowledgeIndex:
    """Builds and queries a reusable Project Intelligence snapshot for coding agents."""

    def __init__(self, indexer: RepositoryIndexer | None = None) -> None:
        self.indexer = indexer or RepositoryIndexer()
        self._snapshots: dict[str, ProjectKnowledgeSnapshot] = {}

    def build(self, project_id: str, root: Path) -> ProjectKnowledgeSnapshot:
        ws = root.resolve()
        scan = self.indexer.scan(ws)
        files = self.indexer._iter_files(ws, max_files=300)
        rel_files = [f.relative_to(ws).as_posix() for f in files]

        api_map: list[dict[str, str]] = []
        tables: list[str] = []
        docs: list[str] = []
        arch_entries: list[str] = []

        for f, rel in zip(files, rel_files, strict=False):
            low = rel.lower()
            if f.suffix.lower() == ".md":
                docs.append(rel)
                if "architecture" in low or "adr" in low or "prd" in low:
                    arch_entries.append(rel)
            if f.suffix.lower() == ".py":
                text = f.read_text(encoding="utf-8", errors="replace")
                for method, route in _ROUTE_RE.findall(text):
                    api_map.append({"method": method.upper(), "path": route, "file": rel})
            if f.suffix.lower() == ".sql":
                text = f.read_text(encoding="utf-8", errors="replace")
                tables.extend(_TABLE_RE.findall(text))

        snap = ProjectKnowledgeSnapshot(
            project_id=project_id,
            root_path=str(ws),
            repository_tree=scan["top_directories"],
            file_index=rel_files,
            symbol_index=scan["symbols"],
            dependency_graph=scan["relationships"],
            dependencies=scan["dependencies"],
            architecture_map=sorted(set(arch_entries)),
            api_map=api_map[:100],
            database_schema=sorted(set(tables)),
            git_history=scan["git_history"],
            project_documentation=docs,
        )
        self._snapshots[project_id] = snap
        return snap

    def retrieve_for_task(self, project_id: str, task_query: str, *, top_k: int = 5) -> dict[str, Any]:
        """Return only the relevant subset of project intelligence for an assigned task."""
        snap = self._snapshots.get(project_id)
        if snap is None:
            raise KeyError(f"No knowledge snapshot indexed for project '{project_id}'.")
        relevant = self.indexer.semantic_retrieve(Path(snap.root_path), task_query, top_k=top_k)
        return {
            "project_id": project_id,
            "architecture_map": snap.architecture_map,
            "api_map": snap.api_map[:20],
            "database_schema": snap.database_schema,
            "dependencies": snap.dependencies,
            "relevant_files": relevant,
            "git_history": snap.git_history[:5],
        }
