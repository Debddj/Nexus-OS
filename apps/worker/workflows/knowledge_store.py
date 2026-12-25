"""Nexus OS — Persistent storage contracts for Project Knowledge snapshots.

Snapshots are persisted as one JSON document per project so a worker restart
does not lose the index. The store is a protocol so a PostgreSQL/pgvector
implementation can replace the JSON store without touching indexing logic.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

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


def default_knowledge_db_path() -> Path:
    env_path = os.environ.get("NEXUS_KNOWLEDGE_DB")
    if env_path:
        return Path(env_path)
    return Path(__file__).resolve().parents[3] / "storage" / "knowledge" / "knowledge.db"


_EMBEDDING_DIM = 16
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
_LANGUAGES = {
    ".py": "python",
    ".js": "javascript_typescript",
    ".jsx": "javascript_typescript",
    ".ts": "javascript_typescript",
    ".tsx": "javascript_typescript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".sql": "sql",
    ".md": "markdown",
}


def _tokens(text: str) -> list[str]:
    return [tok.lower() for tok in _TOKEN_RE.findall(text) if len(tok) > 1]


def _embed_tokens(tokens: list[str]) -> list[float]:
    vector = [0.0] * _EMBEDDING_DIM
    for token in tokens:
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        index = int.from_bytes(digest[:2], "big") % _EMBEDDING_DIM
        sign = 1.0 if digest[2] & 1 else -1.0
        vector[index] += sign
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0.0:
        return [0.0] * _EMBEDDING_DIM
    return [round(value / norm, 6) for value in vector]


def _file_embedding(rel: str, facts: FileKnowledge) -> list[float]:
    routes = " ".join(f"{r.get('method', '')} {r.get('path', '')}" for r in facts.routes)
    text = " ".join(
        [
            rel,
            " ".join(facts.symbols),
            " ".join(facts.imports),
            " ".join(facts.tables),
            routes,
        ]
    )
    embedding = _embed_tokens(_tokens(text))
    if not any(embedding):
        return _embed_tokens(_tokens(facts.hash))
    return embedding


def _cosine(left: list[float], right: list[float]) -> float:
    if not left or not right:
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=False))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return dot / (left_norm * right_norm)


class SQLiteProjectKnowledgeStore:
    """Durable SQLite-backed repository index with metadata, symbols, and embeddings.

    The store keeps the full snapshot JSON for fast incremental rebuilds and
    mirrors file metadata, symbols, dependency edges, and deterministic
    embeddings into normalized tables for project-scoped queries.
    """

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else default_knowledge_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._init_schema()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS knowledge_snapshots (
                project_id TEXT PRIMARY KEY,
                schema_version INTEGER NOT NULL,
                index_version INTEGER NOT NULL,
                root_path TEXT NOT NULL,
                source_commit TEXT,
                fingerprint TEXT NOT NULL DEFAULT '',
                snapshot_json TEXT NOT NULL,
                indexed_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS knowledge_files (
                project_id TEXT NOT NULL,
                path TEXT NOT NULL,
                content_hash TEXT NOT NULL DEFAULT '',
                language TEXT NOT NULL DEFAULT 'unknown',
                size_bytes INTEGER NOT NULL DEFAULT 0,
                symbols_json TEXT NOT NULL DEFAULT '[]',
                imports_json TEXT NOT NULL DEFAULT '[]',
                routes_json TEXT NOT NULL DEFAULT '[]',
                tables_json TEXT NOT NULL DEFAULT '[]',
                embedding_json TEXT NOT NULL DEFAULT '[]',
                is_doc INTEGER NOT NULL DEFAULT 0,
                is_architecture_doc INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (project_id, path)
            );
            CREATE TABLE IF NOT EXISTS knowledge_symbols (
                project_id TEXT NOT NULL,
                file_path TEXT NOT NULL,
                symbol_name TEXT NOT NULL,
                symbol_kind TEXT NOT NULL DEFAULT 'symbol',
                PRIMARY KEY (project_id, file_path, symbol_name)
            );
            CREATE TABLE IF NOT EXISTS knowledge_dependencies (
                project_id TEXT NOT NULL,
                source_path TEXT NOT NULL,
                target TEXT NOT NULL,
                dependency_type TEXT NOT NULL DEFAULT 'import',
                PRIMARY KEY (project_id, source_path, target, dependency_type)
            );
            CREATE TABLE IF NOT EXISTS knowledge_index_versions (
                project_id TEXT NOT NULL,
                index_version INTEGER NOT NULL,
                schema_version INTEGER NOT NULL,
                fingerprint TEXT NOT NULL DEFAULT '',
                changed_files_json TEXT NOT NULL DEFAULT '[]',
                removed_files_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                PRIMARY KEY (project_id, index_version)
            );
            """
        )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _now(self) -> str:
        return datetime.now(UTC).isoformat()

    @staticmethod
    def _validate_project_id(project_id: str) -> str:
        if not project_id or not _SAFE_PROJECT_ID.match(project_id):
            raise ValueError(f"Invalid project_id for knowledge store: {project_id!r}")
        return project_id

    def save(self, snapshot: ProjectKnowledgeSnapshot) -> None:
        project_id = self._validate_project_id(snapshot.project_id)
        now = self._now()
        snapshot_json = json.dumps(snapshot.model_dump(mode="json"), ensure_ascii=False)
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT index_version, updated_at FROM knowledge_snapshots WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            index_version = int(row["index_version"]) + 1 if row else 1
            previous_files = {
                r["path"]: r
                for r in self._conn.execute(
                    """
                    SELECT path, content_hash, language, size_bytes, symbols_json, imports_json,
                           routes_json, tables_json, embedding_json, is_doc, is_architecture_doc
                    FROM knowledge_files WHERE project_id = ?
                    """,
                    (project_id,),
                ).fetchall()
            }
            current_paths = set(snapshot.file_facts)
            changed_paths: list[str] = []
            for rel, facts in snapshot.file_facts.items():
                metadata = self._file_metadata(rel, facts, snapshot.root_path)
                previous = previous_files.get(rel)
                if previous is not None and all(
                    previous[column] == metadata[column]
                    for column in (
                        "content_hash",
                        "language",
                        "size_bytes",
                        "symbols_json",
                        "imports_json",
                        "routes_json",
                        "tables_json",
                        "embedding_json",
                        "is_doc",
                        "is_architecture_doc",
                    )
                ):
                    continue
                changed_paths.append(rel)
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO knowledge_files (
                        project_id, path, content_hash, language, size_bytes,
                        symbols_json, imports_json, routes_json, tables_json,
                        embedding_json, is_doc, is_architecture_doc, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        project_id,
                        rel,
                        metadata["content_hash"],
                        metadata["language"],
                        metadata["size_bytes"],
                        metadata["symbols_json"],
                        metadata["imports_json"],
                        metadata["routes_json"],
                        metadata["tables_json"],
                        metadata["embedding_json"],
                        metadata["is_doc"],
                        metadata["is_architecture_doc"],
                        now,
                    ),
                )
                self._conn.execute(
                    "DELETE FROM knowledge_symbols WHERE project_id = ? AND file_path = ?",
                    (project_id, rel),
                )
                for symbol in facts.symbols:
                    self._conn.execute(
                        """
                        INSERT OR IGNORE INTO knowledge_symbols
                            (project_id, file_path, symbol_name, symbol_kind)
                        VALUES (?, ?, ?, 'symbol')
                        """,
                        (project_id, rel, symbol),
                    )
                self._conn.execute(
                    "DELETE FROM knowledge_dependencies WHERE project_id = ? AND source_path = ?",
                    (project_id, rel),
                )
                for target in facts.imports:
                    self._conn.execute(
                        """
                        INSERT OR IGNORE INTO knowledge_dependencies
                            (project_id, source_path, target, dependency_type)
                        VALUES (?, ?, ?, 'import')
                        """,
                        (project_id, rel, target),
                    )

            removed_paths = sorted(set(previous_files) - current_paths)
            for rel in removed_paths:
                self._conn.execute(
                    "DELETE FROM knowledge_files WHERE project_id = ? AND path = ?",
                    (project_id, rel),
                )
                self._conn.execute(
                    "DELETE FROM knowledge_symbols WHERE project_id = ? AND file_path = ?",
                    (project_id, rel),
                )
                self._conn.execute(
                    "DELETE FROM knowledge_dependencies WHERE project_id = ? AND source_path = ?",
                    (project_id, rel),
                )

            self._conn.execute(
                """
                INSERT INTO knowledge_snapshots (
                    project_id, schema_version, index_version, root_path, source_commit,
                    fingerprint, snapshot_json, indexed_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                    schema_version = excluded.schema_version,
                    index_version = excluded.index_version,
                    root_path = excluded.root_path,
                    source_commit = excluded.source_commit,
                    fingerprint = excluded.fingerprint,
                    snapshot_json = excluded.snapshot_json,
                    indexed_at = excluded.indexed_at,
                    updated_at = excluded.updated_at
                """,
                (
                    project_id,
                    snapshot.schema_version,
                    index_version,
                    snapshot.root_path,
                    snapshot.source_commit,
                    snapshot.fingerprint,
                    snapshot_json,
                    snapshot.indexed_at.astimezone(UTC).isoformat(),
                    now,
                ),
            )
            self._conn.execute(
                """
                INSERT OR REPLACE INTO knowledge_index_versions (
                    project_id, index_version, schema_version, fingerprint,
                    changed_files_json, removed_files_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    index_version,
                    snapshot.schema_version,
                    snapshot.fingerprint,
                    json.dumps(snapshot.changed_files),
                    json.dumps(snapshot.removed_files),
                    now,
                ),
            )

    @staticmethod
    def _file_metadata(rel: str, facts: FileKnowledge, root_path: str) -> dict[str, Any]:
        try:
            size_bytes = Path(root_path, rel).stat().st_size
        except OSError:
            size_bytes = 0
        suffix = Path(rel).suffix.lower()
        embedding = _file_embedding(rel, facts)
        return {
            "content_hash": facts.hash,
            "language": _LANGUAGES.get(suffix, "unknown"),
            "size_bytes": size_bytes,
            "symbols_json": json.dumps(facts.symbols),
            "imports_json": json.dumps(facts.imports),
            "routes_json": json.dumps(facts.routes),
            "tables_json": json.dumps(facts.tables),
            "embedding_json": json.dumps(embedding),
            "is_doc": int(facts.is_doc),
            "is_architecture_doc": int(facts.is_architecture_doc),
        }

    def load(self, project_id: str) -> ProjectKnowledgeSnapshot | None:
        self._validate_project_id(project_id)
        with self._lock:
            row = self._conn.execute(
                "SELECT snapshot_json FROM knowledge_snapshots WHERE project_id = ?",
                (project_id,),
            ).fetchone()
        if row is None:
            return None
        try:
            return ProjectKnowledgeSnapshot.model_validate(json.loads(row["snapshot_json"]))
        except (ValueError, TypeError):
            return None

    def list_project_ids(self) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT project_id FROM knowledge_snapshots ORDER BY project_id"
            ).fetchall()
        return [str(row["project_id"]) for row in rows]

    def delete(self, project_id: str) -> None:
        self._validate_project_id(project_id)
        with self._lock, self._conn:
            for table in (
                "knowledge_snapshots",
                "knowledge_files",
                "knowledge_symbols",
                "knowledge_dependencies",
                "knowledge_index_versions",
            ):
                self._conn.execute(f"DELETE FROM {table} WHERE project_id = ?", (project_id,))

    def get_snapshot_metadata(self, project_id: str) -> dict[str, Any] | None:
        self._validate_project_id(project_id)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT project_id, schema_version, index_version, root_path, source_commit,
                       fingerprint, indexed_at, updated_at
                FROM knowledge_snapshots WHERE project_id = ?
                """,
                (project_id,),
            ).fetchone()
        return dict(row) if row is not None else None

    def get_index_version(self, project_id: str) -> int | None:
        metadata = self.get_snapshot_metadata(project_id)
        return int(metadata["index_version"]) if metadata is not None else None

    def list_index_versions(self, project_id: str) -> list[dict[str, Any]]:
        self._validate_project_id(project_id)
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT index_version, schema_version, fingerprint, changed_files_json,
                       removed_files_json, created_at
                FROM knowledge_index_versions WHERE project_id = ?
                ORDER BY index_version
                """,
                (project_id,),
            ).fetchall()
        return [
            {
                "index_version": int(row["index_version"]),
                "schema_version": int(row["schema_version"]),
                "fingerprint": row["fingerprint"],
                "changed_files": json.loads(row["changed_files_json"]),
                "removed_files": json.loads(row["removed_files_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def list_files(self, project_id: str) -> list[dict[str, Any]]:
        self._validate_project_id(project_id)
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM knowledge_files WHERE project_id = ? ORDER BY path",
                (project_id,),
            ).fetchall()
        return [self._file_row(row) for row in rows]

    def get_file(self, project_id: str, rel_path: str) -> dict[str, Any] | None:
        self._validate_project_id(project_id)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM knowledge_files WHERE project_id = ? AND path = ?",
                (project_id, rel_path),
            ).fetchone()
        return self._file_row(row) if row is not None else None

    @staticmethod
    def _file_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "project_id": row["project_id"],
            "path": row["path"],
            "content_hash": row["content_hash"],
            "language": row["language"],
            "size_bytes": int(row["size_bytes"]),
            "symbols": json.loads(row["symbols_json"]),
            "imports": json.loads(row["imports_json"]),
            "routes": json.loads(row["routes_json"]),
            "tables": json.loads(row["tables_json"]),
            "embedding": json.loads(row["embedding_json"]),
            "is_doc": bool(row["is_doc"]),
            "is_architecture_doc": bool(row["is_architecture_doc"]),
            "updated_at": row["updated_at"],
        }

    def list_symbols(
        self, project_id: str, *, symbol_name: str | None = None, file_path: str | None = None
    ) -> list[dict[str, Any]]:
        self._validate_project_id(project_id)
        clauses = ["project_id = ?"]
        params: list[Any] = [project_id]
        if symbol_name is not None:
            clauses.append("symbol_name = ?")
            params.append(symbol_name)
        if file_path is not None:
            clauses.append("file_path = ?")
            params.append(file_path)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT file_path, symbol_name, symbol_kind FROM knowledge_symbols "
                f"WHERE {' AND '.join(clauses)} ORDER BY file_path, symbol_name",
                params,
            ).fetchall()
        return [dict(row) for row in rows]

    def list_dependencies(
        self, project_id: str, *, source_path: str | None = None
    ) -> list[dict[str, Any]]:
        self._validate_project_id(project_id)
        clauses = ["project_id = ?"]
        params: list[Any] = [project_id]
        if source_path is not None:
            clauses.append("source_path = ?")
            params.append(source_path)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT source_path, target, dependency_type FROM knowledge_dependencies "
                f"WHERE {' AND '.join(clauses)} ORDER BY source_path, target",
                params,
            ).fetchall()
        return [dict(row) for row in rows]

    def search_embeddings(
        self, project_id: str, query: str, *, top_k: int = 5
    ) -> list[dict[str, Any]]:
        query_embedding = _embed_tokens(_tokens(query))
        files = self.list_files(project_id)
        ranked = sorted(
            (
                (_cosine(query_embedding, file["embedding"]), file)
                for file in files
            ),
            key=lambda item: item[0],
            reverse=True,
        )
        return [
            {
                "path": file["path"],
                "score": round(score, 4),
                "symbols": file["symbols"],
                "imports": file["imports"],
            }
            for score, file in ranked[:top_k]
            if score > 0.0
        ]
