"""Nexus OS — Isolated parallel development via Git worktrees (Phase 5 Step 5.8).

Worktree lifecycle is tracked in a persistent registry. Cleanup is policy-driven:
successfully integrated worktrees are removed, while failed tasks, merge
conflicts, cancellations, and abandoned worktrees are retained for inspection
and can be discovered/recovered later.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import tempfile
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from apps.worker.workflows.artifacts import FactoryTask, FileConflict


def _run_git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed (exit {proc.returncode}): "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )
    return proc


class WorktreeStatus(str, Enum):
    ACTIVE = "active"
    MERGED = "merged"
    FAILED = "failed"
    CONFLICT = "conflict"
    CANCELLED = "cancelled"
    ABANDONED = "abandoned"


class WorktreeRecord(BaseModel):
    """Persistent record of a worktree and its branch for audit/recovery."""

    model_config = ConfigDict(extra="forbid")

    task_id: str
    run_id: str | None = None
    path: str
    branch: str
    status: WorktreeStatus = WorktreeStatus.ACTIVE
    cleaned: bool = False
    error: str | None = None
    changed_files: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class WorkspaceRetentionPolicy(BaseModel):
    """Decides which worktree states survive cleanup."""

    model_config = ConfigDict(extra="forbid")

    retain_failed: bool = True
    retain_conflicts: bool = True
    retain_cancelled: bool = True
    cleanup_completed: bool = True
    abandoned_after_seconds: float = 3600.0

    def retain(self, status: WorktreeStatus) -> bool:
        if status == WorktreeStatus.FAILED:
            return self.retain_failed
        if status == WorktreeStatus.CONFLICT:
            return self.retain_conflicts
        if status in (
            WorktreeStatus.CANCELLED,
            WorktreeStatus.ABANDONED,
            WorktreeStatus.ACTIVE,
        ):
            return self.retain_cancelled
        return False


class WorktreeWorkspaceManager:
    """Manages an isolated Git repo and per-task Git worktrees for parallel agent edits."""

    def __init__(
        self,
        project_dir: Path,
        *,
        worktrees_root: Path | None = None,
        retention_policy: WorkspaceRetentionPolicy | None = None,
    ) -> None:
        self.project_dir = project_dir.resolve()
        self.worktrees_root = (
            worktrees_root
            or (self.project_dir.parent / f".{self.project_dir.name}-worktrees")
        ).resolve()
        self.retention_policy = retention_policy or WorkspaceRetentionPolicy()
        self._registry_path = self.worktrees_root / ".registry.json"

    # ------------------------------------------------------------------ registry

    def _load_registry(self) -> dict[str, WorktreeRecord]:
        if not self._registry_path.is_file():
            return {}
        try:
            raw = json.loads(self._registry_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        items = raw.get("worktrees", []) if isinstance(raw, dict) else raw
        records: dict[str, WorktreeRecord] = {}
        if isinstance(items, list):
            for item in items:
                try:
                    rec = WorktreeRecord.model_validate(item)
                except ValueError:
                    continue
                records[self._record_key(rec.path)] = rec
        return records

    @staticmethod
    def _record_key(path: str) -> str:
        return str(Path(path).resolve())

    def _save_registry(self, records: dict[str, WorktreeRecord]) -> None:
        self.worktrees_root.mkdir(parents=True, exist_ok=True)
        payload = {
            "worktrees": [r.model_dump(mode="json") for r in records.values()],
        }
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.worktrees_root), prefix=".registry-", suffix=".json"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False)
            os.replace(tmp_name, self._registry_path)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)

    def _upsert_record(self, record: WorktreeRecord) -> WorktreeRecord:
        records = self._load_registry()
        records[self._record_key(record.path)] = record
        self._save_registry(records)
        return record

    def _update_record(
        self,
        path: Path,
        *,
        status: WorktreeStatus | None = None,
        error: str | None = None,
        changed_files: list[str] | None = None,
        cleaned: bool | None = None,
    ) -> WorktreeRecord | None:
        records = self._load_registry()
        key = self._record_key(str(path))
        rec = records.get(key)
        if rec is None:
            return None
        update: dict[str, Any] = {"updated_at": datetime.now(UTC)}
        if status is not None:
            update["status"] = status
        if error is not None:
            update["error"] = error
        if changed_files is not None:
            update["changed_files"] = changed_files
        if cleaned is not None:
            update["cleaned"] = cleaned
        updated = rec.model_copy(update=update)
        records[key] = updated
        self._save_registry(records)
        return updated

    def list_worktree_records(self, *, run_id: str | None = None) -> list[WorktreeRecord]:
        records = list(self._load_registry().values())
        if run_id is not None:
            records = [r for r in records if r.run_id == run_id]
        return sorted(records, key=lambda r: r.created_at)

    def get_worktree_record(self, task_id: str, *, run_id: str | None = None) -> WorktreeRecord | None:
        for rec in self.list_worktree_records(run_id=run_id):
            if rec.task_id == task_id:
                return rec
        return None

    # ------------------------------------------------------------------ git repo

    def init_repo(self) -> None:
        """Initialize project workspace as a Git repo with an initial commit on main."""
        self.project_dir.mkdir(parents=True, exist_ok=True)
        if not (self.project_dir / ".git").exists():
            _run_git(self.project_dir, "init", "-b", "main")
        _run_git(self.project_dir, "config", "user.name", "Nexus Software Factory")
        _run_git(self.project_dir, "config", "user.email", "factory@nexus.local")

        # Ensure initial commit exists before creating worktrees
        has_head = _run_git(self.project_dir, "rev-parse", "--verify", "HEAD", check=False)
        if has_head.returncode != 0:
            readme = self.project_dir / ".gitkeep"
            if not readme.exists():
                readme.write_text("nexus-factory-init\n", encoding="utf-8")
            _run_git(self.project_dir, "add", ".")
            _run_git(self.project_dir, "commit", "-m", "chore: initialize software factory workspace")

    def create_task_worktree(
        self,
        task: FactoryTask,
        *,
        run_id: str | None = None,
    ) -> tuple[Path, str]:
        """Create a dedicated branch and isolated Git worktree for a single task."""
        self.worktrees_root.mkdir(parents=True, exist_ok=True)
        safe_id = task.task_id.lower().replace(" ", "_")
        branch = f"factory/{safe_id}"
        wt_path = self.worktrees_root / safe_id
        if wt_path.exists():
            _run_git(self.project_dir, "worktree", "remove", "--force", str(wt_path), check=False)
            if wt_path.exists():
                shutil.rmtree(wt_path, ignore_errors=True)
        _run_git(self.project_dir, "branch", "-D", branch, check=False)
        _run_git(self.project_dir, "worktree", "add", "-b", branch, str(wt_path), "HEAD")
        _run_git(wt_path, "config", "user.name", f"Nexus Agent ({task.assigned_agent})")
        _run_git(wt_path, "config", "user.email", f"{task.assigned_agent}@nexus.local")
        now = datetime.now(UTC)
        self._upsert_record(
            WorktreeRecord(
                task_id=task.task_id,
                run_id=run_id,
                path=str(wt_path),
                branch=branch,
                status=WorktreeStatus.ACTIVE,
                created_at=now,
                updated_at=now,
            )
        )
        return wt_path, branch

    def commit_worktree(self, wt_path: Path, message: str) -> list[str]:
        """Stage and commit all changes inside a task worktree; return changed file list."""
        status = _run_git(wt_path, "status", "--porcelain")
        changed = [
            line[3:].strip().replace("\\", "/")
            for line in status.stdout.splitlines()
            if len(line) >= 4
        ]
        if not changed:
            return []
        _run_git(wt_path, "add", "-A")
        _run_git(wt_path, "commit", "-m", message)
        return changed

    def merge_branch(self, branch: str, *, message: str) -> tuple[bool, str]:
        """Merge a task branch cleanly into the project's main branch."""
        proc = _run_git(
            self.project_dir,
            "merge",
            "--no-ff",
            "-m",
            message,
            branch,
            check=False,
        )
        if proc.returncode == 0:
            return True, proc.stdout.strip()
        _run_git(self.project_dir, "merge", "--abort", check=False)
        return False, (proc.stderr.strip() or proc.stdout.strip())

    def remove_worktree(
        self,
        wt_path: Path,
        branch: str | None = None,
        *,
        force: bool = False,
    ) -> bool:
        """Remove a worktree unless its registry status is retained by policy."""
        if not force:
            key = self._record_key(str(wt_path))
            record = self._load_registry().get(key)
            if record is not None and not record.cleaned:
                if record.status == WorktreeStatus.FAILED and self.retention_policy.retain_failed:
                    return False
                if (
                    record.status == WorktreeStatus.CONFLICT
                    and self.retention_policy.retain_conflicts
                ):
                    return False
        _run_git(self.project_dir, "worktree", "remove", "--force", str(wt_path), check=False)
        if wt_path.exists():
            shutil.rmtree(wt_path, ignore_errors=True)
        if branch:
            _run_git(self.project_dir, "branch", "-D", branch, check=False)
        self._update_record(wt_path, cleaned=True)
        return True

    def cleanup_all_worktrees(self) -> list[str]:
        """Remove non-retained worktrees; retained states are never deleted.

        Merged/cleaned worktrees and states the active retention policy does
        not protect are removed. Failed, conflicting, cancelled, active, and
        unregistered directories are preserved for debugging or recovery.
        Returns the task_ids that were removed (empty for unregistered dirs).
        """
        records = self._load_registry()
        retained_paths: set[str] = set()
        for key, rec in records.items():
            if rec.cleaned:
                continue
            if self.retention_policy.retain(rec.status):
                retained_paths.add(key)
        removed_ids: list[str] = []
        if self.worktrees_root.exists():
            for child in list(self.worktrees_root.iterdir()):
                if not child.is_dir() or child.name.startswith("."):
                    continue
                key = self._record_key(str(child))
                if key in retained_paths:
                    continue
                rec = records.get(key)
                if rec is None:
                    # Unknown directory may belong to an in-flight task; keep it.
                    continue
                if rec.cleaned:
                    # Stale leftover directory for an already-cleaned record.
                    _run_git(
                        self.project_dir,
                        "worktree",
                        "remove",
                        "--force",
                        str(child),
                        check=False,
                    )
                    if child.exists():
                        shutil.rmtree(child, ignore_errors=True)
                    continue
                _run_git(
                    self.project_dir, "worktree", "remove", "--force", str(child), check=False
                )
                if child.exists():
                    shutil.rmtree(child, ignore_errors=True)
                updated = rec.model_copy(
                    update={
                        "cleaned": True,
                        "updated_at": datetime.now(UTC),
                    }
                )
                records[key] = updated
                removed_ids.append(rec.task_id)
        self._save_registry(records)
        _run_git(self.project_dir, "worktree", "prune", check=False)
        if self.worktrees_root.exists():
            remaining = [
                p
                for p in self.worktrees_root.iterdir()
                if p.name != ".registry.json" and not p.name.startswith(".registry-")
            ]
            if not remaining:
                shutil.rmtree(self.worktrees_root, ignore_errors=True)
        return removed_ids

    def cleanup_completed_worktrees(self, *, run_id: str | None = None) -> list[str]:
        """Remove only successfully merged worktrees; retained states are untouched."""
        cleaned: list[str] = []
        records = self._load_registry()
        now = datetime.now(UTC)
        changed = False
        for key, rec in records.items():
            if run_id is not None and rec.run_id != run_id:
                continue
            if rec.status != WorktreeStatus.MERGED or rec.cleaned:
                continue
            wt_path = Path(rec.path)
            _run_git(self.project_dir, "worktree", "remove", "--force", str(wt_path), check=False)
            if wt_path.exists():
                shutil.rmtree(wt_path, ignore_errors=True)
            _run_git(self.project_dir, "branch", "-D", rec.branch, check=False)
            records[key] = rec.model_copy(update={"cleaned": True, "updated_at": now})
            cleaned.append(rec.task_id)
            changed = True
        if changed:
            self._save_registry(records)
        _run_git(self.project_dir, "worktree", "prune", check=False)
        return cleaned

    def finalize_run(self, run_id: str, *, policy: WorkspaceRetentionPolicy | None = None) -> None:
        """Apply the retention policy at the end of a run without touching retained worktrees."""
        active_policy = policy or self.retention_policy
        if active_policy.cleanup_completed:
            self.cleanup_completed_worktrees(run_id=run_id)
        else:
            # Even without automatic cleanup, merged worktrees must not leak.
            self.cleanup_completed_worktrees(run_id=run_id)

    def mark_run_cancelled(self, run_id: str) -> None:
        records = self._load_registry()
        now = datetime.now(UTC)
        changed = False
        for key, rec in records.items():
            if rec.run_id != run_id or rec.status != WorktreeStatus.ACTIVE:
                continue
            records[key] = rec.model_copy(
                update={"status": WorktreeStatus.CANCELLED, "updated_at": now}
            )
            changed = True
        if changed:
            self._save_registry(records)

    # ------------------------------------------------------------------ recovery

    def discover_abandoned_worktrees(
        self,
        *,
        max_age_seconds: float | None = None,
    ) -> list[WorktreeRecord]:
        """Find retained/abandoned worktrees that can be cleaned by recovery."""
        threshold = self.retention_policy.abandoned_after_seconds if max_age_seconds is None else max_age_seconds
        now = datetime.now(UTC)
        records = self._load_registry()
        abandoned: dict[str, WorktreeRecord] = {}
        for key, rec in records.items():
            if rec.cleaned:
                continue
            age = (now - rec.updated_at).total_seconds()
            wt_path = Path(rec.path)
            if not wt_path.exists():
                continue
            if rec.status in (
                WorktreeStatus.ACTIVE,
                WorktreeStatus.ABANDONED,
                WorktreeStatus.CANCELLED,
            ) and age >= threshold:
                updated = rec.model_copy(
                    update={"status": WorktreeStatus.ABANDONED, "updated_at": now}
                )
                records[key] = updated
                abandoned[key] = updated
        if abandoned:
            self._save_registry(records)
        return list(abandoned.values())

    def cleanup_abandoned_worktrees(
        self,
        *,
        max_age_seconds: float | None = None,
        dry_run: bool = False,
    ) -> list[str]:
        """Clean abandoned worktrees and branches discovered by recovery."""
        candidates = self.discover_abandoned_worktrees(max_age_seconds=max_age_seconds)
        cleaned_ids: list[str] = []
        for rec in candidates:
            cleaned_ids.append(rec.task_id)
            if dry_run:
                continue
            self.remove_worktree(Path(rec.path), rec.branch)
            self._update_record(
                Path(rec.path), status=WorktreeStatus.ABANDONED, cleaned=True
            )
        return cleaned_ids

    # ------------------------------------------------------------------ commits

    def commit_all(self, message: str) -> bool:
        status = _run_git(self.project_dir, "status", "--porcelain")
        if not status.stdout.strip():
            return False
        _run_git(self.project_dir, "add", "-A")
        _run_git(self.project_dir, "commit", "-m", message)
        return True

    def commit_history(self, *, limit: int = 30) -> list[str]:
        proc = _run_git(
            self.project_dir,
            "log",
            f"-n{limit}",
            "--pretty=format:%h %s",
            check=False,
        )
        if proc.returncode != 0:
            return []
        return [line.strip() for line in proc.stdout.splitlines() if line.strip()]

    # ------------------------------------------------------------------ execution

    async def execute_wave_concurrently(
        self,
        tasks: list[FactoryTask],
        executor,
        conflicts: list[FileConflict] | None = None,
        *,
        max_concurrency: int = 4,
        retain_failed_worktrees: bool | None = None,
        retention_policy: WorkspaceRetentionPolicy | None = None,
        run_id: str | None = None,
    ) -> dict[str, tuple[list[str], str | None, str]]:
        """Run independent tasks in isolated worktrees with semaphore limits."""
        policy = retention_policy or self.retention_policy
        if retain_failed_worktrees is not None:
            policy = policy.model_copy(
                update={"retain_failed": retain_failed_worktrees}
            )
        conflict_task_ids = {
            tid for c in (conflicts or []) for tid in c.task_ids
        }
        semaphore = asyncio.Semaphore(max(1, max_concurrency))
        results: dict[str, tuple[list[str], str | None, str]] = {}

        async def _run_one(task: FactoryTask) -> tuple[str, Path, str, list[str], str | None]:
            async with semaphore:
                wt_path, branch = self.create_task_worktree(task, run_id=run_id)
                task_err: str | None = None
                changed: list[str] = []
                try:
                    await executor(task, wt_path)
                    changed = self.commit_worktree(
                        wt_path,
                        f"feat({task.assigned_agent}): {task.title} [{task.task_id}]",
                    )
                except asyncio.CancelledError:
                    self._update_record(
                        wt_path,
                        status=WorktreeStatus.CANCELLED,
                        error="Task execution cancelled.",
                    )
                    raise
                except Exception as exc:
                    task_err = str(exc)
                    self._update_record(
                        wt_path,
                        status=WorktreeStatus.FAILED,
                        error=task_err,
                        changed_files=changed,
                    )
                return task.task_id, wt_path, branch, changed, task_err

        # Run every task in its own worktree concurrently (bounded by semaphore)
        wave_outcomes = await asyncio.gather(*(_run_one(t) for t in tasks))

        # Merge sequentially on main so merges never race; apply retention policy
        for tid, wt_path, branch, changed, task_err in wave_outcomes:
            if task_err is not None:
                if not policy.retain(WorktreeStatus.FAILED):
                    self.remove_worktree(wt_path, branch)
                results[tid] = (changed, task_err, branch)
                continue
            if tid in conflict_task_ids:
                ok, merge_msg = self.merge_branch(
                    branch,
                    message=f"merge({tid}): integrate task branch",
                )
                if not ok:
                    err = f"Merge conflict requiring integration task: {merge_msg}"
                    self._update_record(
                        wt_path,
                        status=WorktreeStatus.CONFLICT,
                        error=err,
                        changed_files=changed,
                    )
                    if not policy.retain(WorktreeStatus.CONFLICT):
                        self.remove_worktree(wt_path, branch)
                    results[tid] = (changed, err, branch)
                    continue
            elif changed:
                ok, merge_msg = self.merge_branch(
                    branch,
                    message=f"merge({tid}): integrate {branch}",
                )
                if not ok:
                    err = f"Merge failed: {merge_msg}"
                    self._update_record(
                        wt_path,
                        status=WorktreeStatus.CONFLICT,
                        error=err,
                        changed_files=changed,
                    )
                    if not policy.retain(WorktreeStatus.CONFLICT):
                        self.remove_worktree(wt_path, branch)
                    results[tid] = (changed, err, branch)
                    continue
            self._update_record(
                wt_path,
                status=WorktreeStatus.MERGED,
                changed_files=changed,
            )
            if policy.cleanup_completed:
                self.remove_worktree(wt_path, branch)
            results[tid] = (changed, None, branch)

        return results
