"""Phase 6.5 Stage 7 — Worktree retention and recovery policies.

Verifies that cleanup never deletes failed, conflicting, cancelled, or active
worktrees while merged worktrees are removed, that policy controls retention,
and that abandoned worktrees survive restart and can be discovered/cleaned
through a dry-run-first recovery flow.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from apps.worker.workflows.artifacts import FactoryTask
from apps.worker.workflows.parallel_execution import (
    WorkspaceRetentionPolicy,
    WorktreeStatus,
    WorktreeWorkspaceManager,
)


def _task(task_id: str, title: str | None = None, agent: str = "backend_engineer") -> FactoryTask:
    return FactoryTask(
        task_id=task_id,
        title=title or f"Task {task_id}",
        description="phase 6.5 retention test",
        assigned_agent=agent,
    )


def _branch_exists(project_dir: Path, branch: str) -> bool:
    proc = subprocess.run(
        ["git", "branch", "--list", branch],
        cwd=str(project_dir),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return bool(proc.stdout.strip())


def test_workspace_retention_policy_matrix() -> None:
    policy = WorkspaceRetentionPolicy()
    assert policy.retain_failed is True
    assert policy.retain_conflicts is True
    assert policy.retain_cancelled is True
    assert policy.cleanup_completed is True
    assert policy.abandoned_after_seconds == 3600.0
    for status in (
        WorktreeStatus.FAILED,
        WorktreeStatus.CONFLICT,
        WorktreeStatus.CANCELLED,
        WorktreeStatus.ABANDONED,
        WorktreeStatus.ACTIVE,
    ):
        assert policy.retain(status) is True
    assert policy.retain(WorktreeStatus.MERGED) is False

    relaxed = WorkspaceRetentionPolicy(
        retain_failed=False,
        retain_conflicts=False,
        retain_cancelled=False,
        cleanup_completed=False,
        abandoned_after_seconds=10.0,
    )
    for status in WorktreeStatus:
        assert relaxed.retain(status) is False
    assert relaxed.cleanup_completed is False
    assert relaxed.abandoned_after_seconds == 10.0


@pytest.mark.asyncio
async def test_cleanup_all_and_finalize_preserve_retained_worktrees(
    tmp_path: Path,
) -> None:
    project = tmp_path / "retention_project"
    mgr = WorktreeWorkspaceManager(project)
    mgr.init_repo()

    tasks = [
        _task("M", "Merge cleanly"),
        _task("F", "Fail task", "qa_engineer"),
        _task("C1", "Conflict A", "frontend_engineer"),
        _task("C2", "Conflict B", "frontend_engineer"),
    ]

    async def executor(task: FactoryTask, wt_path: Path) -> None:
        if task.task_id == "M":
            (wt_path / "merged.txt").write_text("merged", encoding="utf-8")
        elif task.task_id == "F":
            (wt_path / "debug.txt").write_text("keep me", encoding="utf-8")
            raise RuntimeError("simulated failure")
        else:
            (wt_path / "shared.txt").write_text(
                f"from {task.task_id}\n", encoding="utf-8"
            )

    # Keep merged worktrees around so cleanup_all_worktrees is exercised.
    wave_policy = WorkspaceRetentionPolicy(cleanup_completed=False)
    results = await mgr.execute_wave_concurrently(
        tasks,
        executor,
        max_concurrency=4,
        retention_policy=wave_policy,
        run_id="run-wave",
    )
    assert results["M"][1] is None
    assert results["C1"][1] is None
    assert "simulated failure" in str(results["F"][1])
    assert "Merge" in str(results["C2"][1])

    records = {r.task_id: r for r in mgr.list_worktree_records(run_id="run-wave")}
    assert records["M"].status == WorktreeStatus.MERGED
    assert records["C1"].status == WorktreeStatus.MERGED
    assert records["F"].status == WorktreeStatus.FAILED
    assert records["C2"].status == WorktreeStatus.CONFLICT
    for tid in ("M", "F", "C1", "C2"):
        assert records[tid].cleaned is False
        assert Path(records[tid].path).exists()

    cancel_path, cancel_branch = mgr.create_task_worktree(
        _task("CANC", "Cancelled task"), run_id="run-cancel"
    )
    mgr.mark_run_cancelled("run-cancel")
    active_path, active_branch = mgr.create_task_worktree(
        _task("ACT", "Active task"), run_id="run-active"
    )
    cancelled_rec = mgr.get_worktree_record("CANC", run_id="run-cancel")
    active_rec = mgr.get_worktree_record("ACT", run_id="run-active")
    assert cancelled_rec.status == WorktreeStatus.CANCELLED
    assert active_rec.status == WorktreeStatus.ACTIVE
    assert cancel_path.exists() and active_path.exists()
    assert _branch_exists(project, cancel_branch)
    assert _branch_exists(project, active_branch)

    failed_path = Path(records["F"].path)
    conflict_path = Path(records["C2"].path)
    # Direct cleanup refuses retained failed/conflicting worktrees.
    assert mgr.remove_worktree(failed_path, records["F"].branch) is False
    assert failed_path.exists()
    assert mgr.remove_worktree(conflict_path, records["C2"].branch) is False
    assert conflict_path.exists()
    assert mgr.get_worktree_record("F").cleaned is False
    assert mgr.get_worktree_record("C2").cleaned is False

    removed = mgr.cleanup_all_worktrees()
    assert set(removed) == {"M", "C1"}
    assert not Path(records["M"].path).exists()
    assert not Path(records["C1"].path).exists()
    for retained_path in (failed_path, conflict_path, cancel_path, active_path):
        assert retained_path.exists()
    after_cleanup = {r.task_id: r for r in mgr.list_worktree_records()}
    assert after_cleanup["M"].cleaned is True
    assert after_cleanup["C1"].cleaned is True
    for tid in ("F", "C2", "CANC", "ACT"):
        assert after_cleanup[tid].cleaned is False
    assert after_cleanup["F"].status == WorktreeStatus.FAILED
    assert after_cleanup["C2"].status == WorktreeStatus.CONFLICT
    assert after_cleanup["CANC"].status == WorktreeStatus.CANCELLED
    assert after_cleanup["ACT"].status == WorktreeStatus.ACTIVE

    # A fresh manager sees the durable registry state.
    restarted = WorktreeWorkspaceManager(project)
    persisted = {r.task_id: r for r in restarted.list_worktree_records()}
    assert persisted["F"].status == WorktreeStatus.FAILED
    assert Path(persisted["F"].path).exists()
    assert persisted["M"].cleaned is True
    assert restarted.cleanup_all_worktrees() == []

    # finalize_run removes merged worktrees but preserves retained states.
    async def final_executor(_task: FactoryTask, wt_path: Path) -> None:
        (wt_path / "final.txt").write_text("final", encoding="utf-8")

    final_results = await mgr.execute_wave_concurrently(
        [_task("M2", "Finalized task")],
        final_executor,
        retention_policy=WorkspaceRetentionPolicy(cleanup_completed=False),
        run_id="run-finalize",
    )
    assert final_results["M2"][1] is None
    m2_record = mgr.get_worktree_record("M2", run_id="run-finalize")
    assert m2_record.status == WorktreeStatus.MERGED
    assert not m2_record.cleaned and Path(m2_record.path).exists()

    mgr.finalize_run("run-finalize")
    assert not Path(m2_record.path).exists()
    assert mgr.get_worktree_record("M2").cleaned is True
    for retained_path in (failed_path, conflict_path, cancel_path, active_path):
        assert retained_path.exists()

    # Explicit force removal bypasses retention and removes the branch too.
    assert mgr.remove_worktree(failed_path, records["F"].branch, force=True) is True
    assert not failed_path.exists()
    assert _branch_exists(project, records["F"].branch) is False
    assert mgr.get_worktree_record("F").cleaned is True
    assert conflict_path.exists()
    assert cancel_path.exists()
    assert active_path.exists()


@pytest.mark.asyncio
async def test_abandoned_worktree_discovery_dry_run_and_cleanup_after_restart(
    tmp_path: Path,
) -> None:
    project = tmp_path / "abandoned_project"
    mgr = WorktreeWorkspaceManager(project)
    mgr.init_repo()

    async def fail_executor(_task: FactoryTask, _wt_path: Path) -> None:
        raise RuntimeError("failed task stays retained")

    failed_results = await mgr.execute_wave_concurrently(
        [_task("FAIL", "Failing task")], fail_executor, run_id="run-fail"
    )
    assert "failed task stays retained" in str(failed_results["FAIL"][1])
    failed_record = mgr.get_worktree_record("FAIL", run_id="run-fail")
    assert failed_record.status == WorktreeStatus.FAILED
    failed_path = Path(failed_record.path)
    assert failed_path.exists()

    active_path, active_branch = mgr.create_task_worktree(
        _task("A", "Active orphan"), run_id="run-a"
    )
    cancel_path, cancel_branch = mgr.create_task_worktree(
        _task("C", "Cancelled orphan"), run_id="run-c"
    )
    mgr.mark_run_cancelled("run-c")
    assert mgr.get_worktree_record("A").status == WorktreeStatus.ACTIVE
    assert mgr.get_worktree_record("C").status == WorktreeStatus.CANCELLED

    # Fresh worktrees are not abandoned until their age threshold is met.
    assert mgr.discover_abandoned_worktrees(max_age_seconds=3600.0) == []

    # Restart from the persisted registry and discover active/cancelled work.
    restarted = WorktreeWorkspaceManager(project)
    discovered = restarted.discover_abandoned_worktrees(max_age_seconds=0.0)
    by_id = {r.task_id: r for r in discovered}
    assert set(by_id) == {"A", "C"}
    assert by_id["A"].status == WorktreeStatus.ABANDONED
    assert by_id["C"].status == WorktreeStatus.ABANDONED
    assert active_path.exists() and cancel_path.exists()
    assert restarted.get_worktree_record("FAIL").status == WorktreeStatus.FAILED

    third = WorktreeWorkspaceManager(project)
    assert third.get_worktree_record("A").status == WorktreeStatus.ABANDONED
    assert third.get_worktree_record("C").status == WorktreeStatus.ABANDONED

    preview = third.cleanup_abandoned_worktrees(max_age_seconds=0.0, dry_run=True)
    assert set(preview) == {"A", "C"}
    assert active_path.exists() and cancel_path.exists()
    assert _branch_exists(project, active_branch)
    assert _branch_exists(project, cancel_branch)

    cleaned = third.cleanup_abandoned_worktrees(max_age_seconds=0.0)
    assert set(cleaned) == {"A", "C"}
    assert not active_path.exists() and not cancel_path.exists()
    assert _branch_exists(project, active_branch) is False
    assert _branch_exists(project, cancel_branch) is False
    for tid in ("A", "C"):
        record = third.get_worktree_record(tid)
        assert record.cleaned is True
        assert record.status == WorktreeStatus.ABANDONED

    # Retained failed worktrees are untouched by abandonment cleanup.
    failed_after = third.get_worktree_record("FAIL")
    assert failed_after.status == WorktreeStatus.FAILED
    assert failed_after.cleaned is False
    assert failed_path.exists()
    assert _branch_exists(project, failed_record.branch)

    assert third.cleanup_abandoned_worktrees(max_age_seconds=0.0) == []
    third.finalize_run("run-fail")
    assert failed_path.exists()
    assert _branch_exists(project, failed_record.branch)
