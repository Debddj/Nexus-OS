"""Nexus OS — Isolated parallel development via Git worktrees (Phase 5 Step 5.8)."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path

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


class WorktreeWorkspaceManager:
    """Manages an isolated Git repo and per-task Git worktrees for parallel agent edits."""

    def __init__(self, project_dir: Path, *, worktrees_root: Path | None = None) -> None:
        self.project_dir = project_dir.resolve()
        self.worktrees_root = (worktrees_root or (self.project_dir.parent / f".{self.project_dir.name}-worktrees")).resolve()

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

    def create_task_worktree(self, task: FactoryTask) -> tuple[Path, str]:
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

    def remove_worktree(self, wt_path: Path, branch: str | None = None) -> None:
        _run_git(self.project_dir, "worktree", "remove", "--force", str(wt_path), check=False)
        if wt_path.exists():
            shutil.rmtree(wt_path, ignore_errors=True)
        if branch:
            _run_git(self.project_dir, "branch", "-D", branch, check=False)

    def cleanup_all_worktrees(self) -> None:
        if self.worktrees_root.exists():
            for child in list(self.worktrees_root.iterdir()):
                if child.is_dir():
                    _run_git(self.project_dir, "worktree", "remove", "--force", str(child), check=False)
            shutil.rmtree(self.worktrees_root, ignore_errors=True)
        _run_git(self.project_dir, "worktree", "prune", check=False)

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

    async def execute_wave_concurrently(
        self,
        tasks: list[FactoryTask],
        executor,
        conflicts: list[FileConflict] | None = None,
        *,
        max_concurrency: int = 4,
        retain_failed_worktrees: bool = False,
    ) -> dict[str, tuple[list[str], str | None, str]]:
        """Run independent tasks in isolated worktrees with semaphore limits and optional failed-worktree retention."""
        conflict_task_ids = {
            tid for c in (conflicts or []) for tid in c.task_ids
        }
        semaphore = asyncio.Semaphore(max(1, max_concurrency))
        results: dict[str, tuple[list[str], str | None, str]] = {}

        async def _run_one(task: FactoryTask) -> tuple[str, Path, str, list[str], str | None]:
            async with semaphore:
                wt_path, branch = self.create_task_worktree(task)
                task_err: str | None = None
                changed: list[str] = []
                try:
                    await executor(task, wt_path)
                    changed = self.commit_worktree(
                        wt_path,
                        f"feat({task.assigned_agent}): {task.title} [{task.task_id}]",
                    )
                except Exception as exc:
                    task_err = str(exc)
                return task.task_id, wt_path, branch, changed, task_err

        # Run every task in its own worktree concurrently (bounded by semaphore)
        wave_outcomes = await asyncio.gather(*(_run_one(t) for t in tasks))

        # Merge sequentially on main so merges never race; retain failed worktrees when requested
        for tid, wt_path, branch, changed, task_err in wave_outcomes:
            if task_err is not None:
                if not retain_failed_worktrees:
                    self.remove_worktree(wt_path, branch)
                results[tid] = (changed, task_err, branch)
                continue
            if tid in conflict_task_ids:
                ok, merge_msg = self.merge_branch(
                    branch,
                    message=f"merge({tid}): integrate task branch",
                )
                if not ok:
                    if not retain_failed_worktrees:
                        self.remove_worktree(wt_path, branch)
                    results[tid] = (changed, f"Merge conflict requiring integration task: {merge_msg}", branch)
                    continue
            elif changed:
                ok, merge_msg = self.merge_branch(
                    branch,
                    message=f"merge({tid}): integrate {branch}",
                )
                if not ok:
                    if not retain_failed_worktrees:
                        self.remove_worktree(wt_path, branch)
                    results[tid] = (changed, f"Merge failed: {merge_msg}", branch)
                    continue
            self.remove_worktree(wt_path, branch)
            results[tid] = (changed, None, branch)

        return results
