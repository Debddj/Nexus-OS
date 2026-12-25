"""Phase 6.5 Stage 4 — Database-backed repository indexing.

Covers SQLiteProjectKnowledgeStore metadata, symbols, dependencies, embeddings,
incremental index versioning, project isolation, deletion, and reload across
fresh store instances.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from apps.worker.workflows.knowledge_store import (
    SQLiteProjectKnowledgeStore,
)
from apps.worker.workflows.project_knowledge import (
    ProjectKnowledgeIndex,
    ProjectKnowledgeSnapshot,
)


def _write_project(ws: Path) -> dict[str, str]:
    (ws / "api").mkdir(parents=True, exist_ok=True)
    (ws / "docs").mkdir(parents=True, exist_ok=True)
    contents = {
        "api/auth.py": (
            "import hashlib\n"
            "from api.users import list_users\n\n"
            "def login(user: str) -> bool:\n"
            "    return bool(user)\n\n"
            "def logout(user: str) -> None:\n"
            "    return None\n"
        ),
        "api/users.py": (
            "def list_users():\n"
            "    return []\n"
        ),
        "api/routes.py": (
            "from fastapi import APIRouter\n"
            "router = APIRouter()\n\n"
            "@router.get('/health')\n"
            "def health():\n"
            "    return {'ok': True}\n"
        ),
        "schema.sql": (
            "CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY);\n"
            "CREATE TABLE audit_log (id INTEGER);\n"
        ),
        "docs/ARCHITECTURE.md": "# Architecture\n\nService layers.\n",
    }
    for rel, content in contents.items():
        path = ws / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return contents


def _store_files(store: SQLiteProjectKnowledgeStore, project_id: str) -> dict[str, dict[str, Any]]:
    return {row["path"]: row for row in store.list_files(project_id)}


def test_sqlite_knowledge_store_persists_metadata_symbols_dependencies_and_embeddings(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "project"
    _write_project(ws)
    db_path = tmp_path / "knowledge.db"

    store = SQLiteProjectKnowledgeStore(db_path)
    index = ProjectKnowledgeIndex(store=store)
    snapshot = index.build("PRJ-K", ws)
    assert snapshot.project_id == "PRJ-K"
    assert store.get_index_version("PRJ-K") == 1
    assert store.list_project_ids() == ["PRJ-K"]

    metadata = store.get_snapshot_metadata("PRJ-K")
    assert metadata is not None
    assert metadata["project_id"] == "PRJ-K"
    assert metadata["index_version"] == 1
    assert metadata["schema_version"] == snapshot.schema_version
    assert metadata["root_path"] == str(ws.resolve())
    assert metadata["fingerprint"] == snapshot.fingerprint
    assert metadata["indexed_at"] and metadata["updated_at"]
    assert store.get_snapshot_metadata("PRJ-MISSING") is None
    assert store.get_index_version("PRJ-MISSING") is None

    # A fresh store instance proves state came from SQLite, not process memory.
    fresh = SQLiteProjectKnowledgeStore(db_path)
    assert fresh.list_project_ids() == ["PRJ-K"]
    loaded = fresh.load("PRJ-K")
    assert loaded is not None
    assert loaded.project_id == snapshot.project_id
    assert loaded.fingerprint == snapshot.fingerprint
    assert loaded.root_path == snapshot.root_path
    assert set(loaded.file_index) == set(snapshot.file_index)
    assert fresh.load("PRJ-MISSING") is None

    files = _store_files(fresh, "PRJ-K")
    assert set(files) == {
        "api/auth.py",
        "api/users.py",
        "api/routes.py",
        "schema.sql",
        "docs/ARCHITECTURE.md",
    }

    auth = files["api/auth.py"]
    assert auth["project_id"] == "PRJ-K"
    assert auth["language"] == "python"
    assert auth["size_bytes"] == (ws / "api/auth.py").stat().st_size
    assert auth["content_hash"] == snapshot.file_hashes["api/auth.py"]
    assert {"login", "logout"} <= set(auth["symbols"])
    assert {"hashlib", "api.users"} <= set(auth["imports"])
    assert auth["is_doc"] is False
    assert auth["is_architecture_doc"] is False
    assert len(auth["embedding"]) == 16
    assert any(value != 0.0 for value in auth["embedding"])
    assert auth["updated_at"]
    assert fresh.get_file("PRJ-K", "api/auth.py") == auth
    assert fresh.get_file("PRJ-K", "missing.py") is None

    routes = files["api/routes.py"]
    assert routes["routes"] == [
        {"method": "GET", "path": "/health", "file": "api/routes.py"}
    ]
    assert routes["symbols"] == ["health"]
    assert "fastapi" in routes["imports"]

    schema = files["schema.sql"]
    assert schema["language"] == "sql"
    assert schema["tables"] == ["users", "audit_log"]
    assert schema["symbols"] == []

    doc = files["docs/ARCHITECTURE.md"]
    assert doc["language"] == "markdown"
    assert doc["is_doc"] is True
    assert doc["is_architecture_doc"] is True
    assert doc["symbols"] == []
    assert doc["size_bytes"] == (ws / "docs/ARCHITECTURE.md").stat().st_size

    # Normalized symbol table supports project-scoped and column filters.
    login_symbols = fresh.list_symbols("PRJ-K", symbol_name="login")
    assert login_symbols == [
        {"file_path": "api/auth.py", "symbol_name": "login", "symbol_kind": "symbol"}
    ]
    user_symbols = fresh.list_symbols("PRJ-K", file_path="api/users.py")
    assert [row["symbol_name"] for row in user_symbols] == ["list_users"]
    assert fresh.list_symbols("PRJ-K", symbol_name="does_not_exist") == []
    assert fresh.list_symbols("PRJ-OTHER") == []

    # Normalized dependency edges from parsed imports.
    auth_dependencies = fresh.list_dependencies("PRJ-K", source_path="api/auth.py")
    assert [(row["source_path"], row["target"], row["dependency_type"]) for row in auth_dependencies] == [
        ("api/auth.py", "api.users", "import"),
        ("api/auth.py", "hashlib", "import"),
    ]
    assert len(fresh.list_dependencies("PRJ-K")) >= 2
    assert fresh.list_dependencies("PRJ-OTHER") == []

    # Deterministic embeddings rank the relevant file first.
    hits = fresh.search_embeddings("PRJ-K", "login hashlib users", top_k=2)
    assert len(hits) == 2
    assert hits[0]["path"] == "api/auth.py"
    assert hits[0]["score"] > 0.0
    assert set(hits[0]) == {"path", "score", "symbols", "imports"}
    assert {"login", "logout"} <= set(hits[0]["symbols"])
    assert {"hashlib", "api.users"} <= set(hits[0]["imports"])
    assert hits[0]["score"] >= hits[1]["score"]
    assert fresh.search_embeddings("PRJ-K", "") == []

    store.close()
    fresh.close()


def test_sqlite_knowledge_store_incremental_versions_reuse_and_removed_files(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "project"
    _write_project(ws)
    db_path = tmp_path / "knowledge.db"

    store = SQLiteProjectKnowledgeStore(db_path)
    snapshot1 = ProjectKnowledgeIndex(store=store).build("PRJ-K", ws)
    assert store.get_index_version("PRJ-K") == 1
    versions = store.list_index_versions("PRJ-K")
    assert len(versions) == 1
    assert versions[0]["index_version"] == 1
    assert set(versions[0]["changed_files"]) == set(snapshot1.file_index)
    assert versions[0]["removed_files"] == []
    assert versions[0]["fingerprint"] == snapshot1.fingerprint
    assert versions[0]["created_at"]

    # Modify one file, add one file, and remove one file.
    (ws / "api/auth.py").write_text(
        "import json\n"
        "def login(user: str) -> bool:\n"
        "    return bool(json.dumps(user))\n",
        encoding="utf-8",
    )
    (ws / "api/new.py").write_text(
        "def fresh_feature():\n    return 1\n", encoding="utf-8"
    )
    (ws / "schema.sql").unlink()

    fresh = SQLiteProjectKnowledgeStore(db_path)
    snapshot2 = ProjectKnowledgeIndex(store=fresh).build("PRJ-K", ws)
    assert set(snapshot2.changed_files) == {"api/auth.py", "api/new.py"}
    assert snapshot2.removed_files == ["schema.sql"]
    assert "schema.sql" not in snapshot2.file_index
    assert snapshot2.database_schema == []
    # Unchanged per-file facts are reused instead of re-parsed.
    assert snapshot2.file_facts["api/users.py"] == snapshot1.file_facts["api/users.py"]
    assert snapshot2.file_facts["docs/ARCHITECTURE.md"] == snapshot1.file_facts["docs/ARCHITECTURE.md"]
    assert snapshot2.file_facts["api/auth.py"].hash != snapshot1.file_facts["api/auth.py"].hash

    assert fresh.get_index_version("PRJ-K") == 2
    versions = fresh.list_index_versions("PRJ-K")
    assert [v["index_version"] for v in versions] == [1, 2]
    assert set(versions[1]["changed_files"]) == {"api/auth.py", "api/new.py"}
    assert versions[1]["removed_files"] == ["schema.sql"]
    assert versions[1]["fingerprint"] == snapshot2.fingerprint

    files = _store_files(fresh, "PRJ-K")
    assert "schema.sql" not in files
    assert {"login"} <= set(files["api/auth.py"]["symbols"])
    assert "list_users" not in files["api/auth.py"]["symbols"]
    assert files["api/auth.py"]["imports"] == ["json"]
    assert files["api/new.py"]["symbols"] == ["fresh_feature"]
    assert fresh.get_file("PRJ-K", "schema.sql") is None
    assert fresh.list_symbols("PRJ-K", file_path="schema.sql") == []
    assert fresh.list_dependencies("PRJ-K", source_path="api/auth.py") == [
        {
            "source_path": "api/auth.py",
            "target": "json",
            "dependency_type": "import",
        }
    ]
    # Removed file's data is gone from normalized tables.
    all_symbols = fresh.list_symbols("PRJ-K")
    assert all(row["file_path"] != "schema.sql" for row in all_symbols)
    # Embeddings reflect the changed metadata.
    hits = fresh.search_embeddings("PRJ-K", "fresh_feature new", top_k=1)
    assert hits and hits[0]["path"] == "api/new.py"

    # Identical rebuild is a no-op: no new version and no spurious changes.
    noop_store = SQLiteProjectKnowledgeStore(db_path)
    snapshot3 = ProjectKnowledgeIndex(store=noop_store).build("PRJ-K", ws)
    assert snapshot3.fingerprint == snapshot2.fingerprint
    assert snapshot3.changed_files == []
    assert snapshot3.removed_files == []
    assert noop_store.get_index_version("PRJ-K") == 2
    assert len(noop_store.list_index_versions("PRJ-K")) == 2

    # Forced rebuild re-parses everything and records a new snapshot version.
    snapshot4 = ProjectKnowledgeIndex(store=noop_store).build("PRJ-K", ws, force=True)
    assert set(snapshot4.changed_files) == {
        "api/auth.py",
        "api/new.py",
        "api/users.py",
        "api/routes.py",
        "docs/ARCHITECTURE.md",
    }
    assert snapshot4.removed_files == []
    assert noop_store.get_index_version("PRJ-K") == 3
    assert [v["index_version"] for v in noop_store.list_index_versions("PRJ-K")] == [1, 2, 3]

    store.close()
    fresh.close()
    noop_store.close()


def test_sqlite_knowledge_store_project_isolation_delete_and_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws_a = tmp_path / "project_a"
    ws_b = tmp_path / "project_b"
    ws_a.mkdir()
    ws_b.mkdir()
    (ws_a / "auth.py").write_text("def login():\n    return True\n", encoding="utf-8")
    (ws_b / "billing.py").write_text("def charge():\n    return 1\n", encoding="utf-8")

    db_path = tmp_path / "knowledge.db"
    store = SQLiteProjectKnowledgeStore(db_path)
    snapshot_a = ProjectKnowledgeIndex(store=store).build("PRJ-A", ws_a)
    snapshot_b = ProjectKnowledgeIndex(store=store).build("PRJ-B", ws_b)
    assert store.get_index_version("PRJ-A") == 1
    assert store.get_index_version("PRJ-B") == 1
    assert store.list_project_ids() == ["PRJ-A", "PRJ-B"]

    files_a = _store_files(store, "PRJ-A")
    files_b = _store_files(store, "PRJ-B")
    assert set(files_a) == {"auth.py"}
    assert set(files_b) == {"billing.py"}
    assert {row["symbol_name"] for row in store.list_symbols("PRJ-A")} == {"login"}
    assert {row["symbol_name"] for row in store.list_symbols("PRJ-B")} == {"charge"}
    # Per-project index versions are independent.
    ProjectKnowledgeIndex(store=store).build("PRJ-A", ws_a, force=True)
    assert store.get_index_version("PRJ-A") == 2
    assert store.get_index_version("PRJ-B") == 1

    store.delete("PRJ-A")
    assert store.load("PRJ-A") is None
    assert store.get_snapshot_metadata("PRJ-A") is None
    assert store.get_index_version("PRJ-A") is None
    assert store.list_files("PRJ-A") == []
    assert store.list_symbols("PRJ-A") == []
    assert store.list_dependencies("PRJ-A") == []
    assert store.list_index_versions("PRJ-A") == []
    # Deleting one project leaves every other project untouched.
    assert store.list_project_ids() == ["PRJ-B"]
    assert store.load("PRJ-B").fingerprint == snapshot_b.fingerprint
    assert store.load("PRJ-A") is None
    assert _store_files(store, "PRJ-B")["billing.py"]["symbols"] == ["charge"]
    # New build after delete restarts its version sequence.
    snapshot_a2 = ProjectKnowledgeIndex(store=store).build("PRJ-A", ws_a)
    assert snapshot_a2.project_id == "PRJ-A"
    assert store.get_index_version("PRJ-A") == 1
    assert len(store.list_index_versions("PRJ-A")) == 1
    assert snapshot_a.project_id == snapshot_a2.project_id

    store.delete("PRJ-A")
    fresh = SQLiteProjectKnowledgeStore(db_path)
    assert fresh.list_project_ids() == ["PRJ-B"]
    assert fresh.load("PRJ-B") is not None

    # Invalid project identifiers are rejected rather than interpolated.
    bad_snapshot = ProjectKnowledgeSnapshot(project_id="../escape", root_path=str(ws_a))
    with pytest.raises(ValueError):
        fresh.save(bad_snapshot)
    with pytest.raises(ValueError):
        fresh.load("../escape")
    with pytest.raises(ValueError):
        fresh.delete("bad project id")
    with pytest.raises(ValueError):
        fresh.list_files("../escape")
    with pytest.raises(ValueError):
        fresh.get_snapshot_metadata("bad/id")

    # Default database path honors NEXUS_KNOWLEDGE_DB.
    env_db = tmp_path / "env-knowledge.db"
    monkeypatch.setenv("NEXUS_KNOWLEDGE_DB", str(env_db))
    env_store = SQLiteProjectKnowledgeStore()
    try:
        assert env_store.db_path == env_db
        env_store.save(snapshot_b)
        assert env_store.load("PRJ-B") is not None
    finally:
        env_store.close()

    store.close()
    fresh.close()


def test_sqlite_knowledge_store_retrieve_for_task_from_persisted_snapshot(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "project"
    _write_project(ws)
    db_path = tmp_path / "knowledge.db"

    store = SQLiteProjectKnowledgeStore(db_path)
    index = ProjectKnowledgeIndex(store=store)
    index.build("PRJ-K", ws)
    store.close()

    # New index instance with no in-memory state retrieves from SQLite.
    fresh_store = SQLiteProjectKnowledgeStore(db_path)
    fresh_index = ProjectKnowledgeIndex(store=fresh_store)
    subset = fresh_index.retrieve_for_task("PRJ-K", "login auth function", top_k=2)
    assert subset["project_id"] == "PRJ-K"
    assert subset["relevant_files"]
    assert subset["relevant_files"][0]["path"] == "api/auth.py"
    assert subset["relevant_files"][0]["score"] > 0
    assert "docs/ARCHITECTURE.md" in subset["architecture_map"]
    assert subset["api_map"]
    assert "users" in subset["database_schema"]
    assert isinstance(subset["dependencies"], dict)
    with pytest.raises(KeyError):
        fresh_index.retrieve_for_task("PRJ-MISSING", "login")
    fresh_store.close()
