"""Nexus OS — Project Knowledge Index (Improvement 3).

Maintains a persistent, incrementally-updated project intelligence view across
all 9 required facets: Repository Tree, File Index, Symbol Index, Dependency
Graph, Architecture Map, API Map, Database Schema, Git History, and Project
Documentation.

Snapshots are persisted through a :class:`ProjectKnowledgeStore` (JSON-per-project
by default). Rebuilds reuse per-file facts for unchanged files (matched by content
hash and git commit SHA) and only re-parse added/modified files.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from apps.worker.workflows.knowledge_store import (
    KNOWLEDGE_SCHEMA_VERSION,
    FileKnowledge,
    JsonProjectKnowledgeStore,
    ProjectKnowledgeSnapshot,
    ProjectKnowledgeStore,
    SQLiteProjectKnowledgeStore,
)
from apps.worker.workflows.repo_indexer import (
    _CODE_EXTS,
    RepositoryIndexer,
    _extract_dependencies,
    _extract_symbols_and_imports,
)

__all__ = [
    "FileKnowledge",
    "ProjectKnowledgeIndex",
    "ProjectKnowledgeSnapshot",
    "ProjectKnowledgeStore",
    "SQLiteProjectKnowledgeStore",
]

_ROUTE_RE = re.compile(r"@(?:router|app)\.(get|post|put|patch|delete)\(\s*['\"]([^'\"]+)['\"]", re.I)
_TABLE_RE = re.compile(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([a-zA-Z0-9_]+)", re.I)


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def _git(root: Path, *args: str) -> str:
    if not (root / ".git").exists():
        return ""
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip()


def _build_file_facts(path: Path, rel: str) -> FileKnowledge:
    suffix = path.suffix.lower()
    facts = FileKnowledge(hash=_hash_file(path))
    if suffix == ".md":
        facts.is_doc = True
        low = rel.lower()
        facts.is_architecture_doc = "architecture" in low or "adr" in low or "prd" in low
        return facts
    if suffix == ".sql":
        text = path.read_text(encoding="utf-8", errors="replace")
        facts.tables = _TABLE_RE.findall(text)
        return facts
    if suffix in _CODE_EXTS:
        try:
            symbols, imports = _extract_symbols_and_imports(path)
        except OSError:
            symbols, imports = [], []
        facts.symbols = symbols
        facts.imports = imports
    if suffix == ".py":
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        facts.routes = [
            {"method": method.upper(), "path": route, "file": rel}
            for method, route in _ROUTE_RE.findall(text)
        ]
    return facts


def _default_knowledge_dir() -> Path:
    env_dir = os.environ.get("NEXUS_KNOWLEDGE_DIR")
    if env_dir:
        return Path(env_dir)
    return Path(__file__).resolve().parents[3] / "storage" / "knowledge"


def _fingerprint(file_hashes: dict[str, str]) -> str:
    encoded = json.dumps(sorted(file_hashes.items()), separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class ProjectKnowledgeIndex:
    """Builds, persists, and queries a reusable Project Intelligence snapshot."""

    def __init__(
        self,
        indexer: RepositoryIndexer | None = None,
        store: ProjectKnowledgeStore | None = None,
    ) -> None:
        self.indexer = indexer or RepositoryIndexer()
        self.store: ProjectKnowledgeStore = store or JsonProjectKnowledgeStore(
            _default_knowledge_dir()
        )
        # Read-through cache only; durable state lives in self.store.
        self._snapshots: dict[str, ProjectKnowledgeSnapshot] = {}

    def _load_snapshot(self, project_id: str) -> ProjectKnowledgeSnapshot | None:
        cached = self._snapshots.get(project_id)
        if cached is not None:
            return cached
        loaded = self.store.load(project_id)
        if loaded is not None:
            self._snapshots[project_id] = loaded
        return loaded

    def build(
        self,
        project_id: str,
        root: Path,
        *,
        force: bool = False,
    ) -> ProjectKnowledgeSnapshot:
        ws = root.resolve()
        files = self.indexer._iter_files(ws, max_files=300)
        rel_files = [f.relative_to(ws).as_posix() for f in files]
        current_hashes = {
            rel: _hash_file(f) for f, rel in zip(files, rel_files, strict=False)
        }
        fp = _fingerprint(current_hashes)
        previous = None if force else self.store.load(project_id)
        if (
            previous is not None
            and previous.root_path == str(ws)
            and previous.schema_version == KNOWLEDGE_SCHEMA_VERSION
            and previous.fingerprint == fp
        ):
            unchanged = previous.model_copy(update={"changed_files": [], "removed_files": []})
            self._snapshots[project_id] = unchanged
            return unchanged

        same_root = (
            previous is not None
            and previous.root_path == str(ws)
            and previous.schema_version == KNOWLEDGE_SCHEMA_VERSION
        )
        old_facts = previous.file_facts if same_root and previous is not None else {}

        file_facts: dict[str, FileKnowledge] = {}
        changed: list[str] = []
        for f, rel in zip(files, rel_files, strict=False):
            old = old_facts.get(rel)
            if old is not None and old.hash == current_hashes[rel]:
                file_facts[rel] = old
            else:
                file_facts[rel] = _build_file_facts(f, rel)
                changed.append(rel)
        removed = sorted(set(old_facts) - set(file_facts)) if same_root else []
        if previous is None:
            changed = list(rel_files)

        symbol_index = {
            rel: facts.symbols for rel, facts in file_facts.items() if facts.symbols
        }
        dependency_graph = {
            rel: facts.imports for rel, facts in file_facts.items() if facts.imports
        }
        api_map = [
            route
            for rel in rel_files
            for route in file_facts[rel].routes
        ][:100]
        tables = sorted({t for facts in file_facts.values() for t in facts.tables})
        docs = [rel for rel in rel_files if file_facts[rel].is_doc]
        arch_entries = [rel for rel in rel_files if file_facts[rel].is_architecture_doc]
        repo_tree = sorted(
            {rel.split("/", 1)[0] for rel in rel_files if "/" in rel}
        )
        deps = _extract_dependencies(ws)
        git_history_raw = _git(ws, "log", "-n", "10", "--pretty=format:%h %s")
        git_history = [ln.strip() for ln in git_history_raw.splitlines() if ln.strip()]
        source_commit = _git(ws, "rev-parse", "HEAD") or None

        snap = ProjectKnowledgeSnapshot(
            project_id=project_id,
            root_path=str(ws),
            source_commit=source_commit,
            fingerprint=fp,
            file_hashes=current_hashes,
            file_facts=file_facts,
            repository_tree=repo_tree,
            file_index=rel_files,
            symbol_index=symbol_index,
            dependency_graph=dependency_graph,
            dependencies=deps,
            architecture_map=sorted(set(arch_entries)),
            api_map=api_map,
            database_schema=tables,
            git_history=git_history,
            project_documentation=docs,
            changed_files=changed,
            removed_files=removed,
        )
        self._snapshots[project_id] = snap
        self.store.save(snap)
        return snap

    def load(self, project_id: str) -> ProjectKnowledgeSnapshot:
        snap = self._load_snapshot(project_id)
        if snap is None:
            raise KeyError(f"No knowledge snapshot indexed for project '{project_id}'.")
        return snap

    def retrieve_for_task(self, project_id: str, task_query: str, *, top_k: int = 5) -> dict[str, Any]:
        """Return only the relevant subset of project intelligence for an assigned task."""
        snap = self._load_snapshot(project_id)
        if snap is None:
            raise KeyError(f"No knowledge snapshot indexed for project '{project_id}'.")
        relevant = self.indexer.semantic_retrieve(Path(snap.root_path), task_query, top_k=top_k)
        return {
            "project_id": project_id,
            "source_commit": snap.source_commit,
            "architecture_map": snap.architecture_map,
            "api_map": snap.api_map[:20],
            "database_schema": snap.database_schema,
            "dependencies": snap.dependencies,
            "relevant_files": relevant,
            "git_history": snap.git_history[:5],
        }
