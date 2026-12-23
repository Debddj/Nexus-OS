"""Nexus OS — End-to-End Multi-Agent Software Development Factory (Steps 5.5–5.12)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from apps.worker.workflows.artifacts import (
    ArchitectureSpec,
    CodeReviewReport,
    DeliveryPackage,
    FactoryTask,
    FileConflict,
    ProductRequirementsDoc,
    RepairAttempt,
    SecurityAuditReport,
    TaskDependencyGraph,
    TestRunSummary,
)
from apps.worker.workflows.factory_agents import (
    ArchitectAgent,
    CodeReviewerAgent,
    DebuggerAgent,
    ProductManagerAgent,
    ProjectPlannerAgent,
    SecurityAuditorAgent,
    build_default_task_file_payload,
)
from apps.worker.workflows.parallel_execution import WorktreeWorkspaceManager
from apps.worker.workflows.testing_runner import FactoryTestRunner
from packages.agent_registry import AgentRegistry, build_default_registry

TaskExecutorFn = Callable[[FactoryTask, Path, ProductRequirementsDoc], Awaitable[None]]
RepairHandlerFn = Callable[[Any, Path, int], Awaitable[str]]
FactoryEventFn = Callable[[str, dict[str, Any]], Awaitable[None]]


class FactoryRunResult(BaseModel):
    """Complete auditable snapshot of a Software Factory execution."""

    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(default_factory=lambda: f"fac_{uuid4().hex[:12]}")
    project_name: str
    request: str
    workspace_path: str
    status: str  # awaiting_prd_review | running | completed | escalated | blocked_review
    prd: ProductRequirementsDoc
    architecture: ArchitectureSpec
    tasks: list[FactoryTask]
    task_classification: dict[str, list[str]]
    conflicts: list[FileConflict] = Field(default_factory=list)
    test_summary: TestRunSummary | None = None
    repair_attempts: list[RepairAttempt] = Field(default_factory=list)
    security_report: SecurityAuditReport | None = None
    code_review: CodeReviewReport | None = None
    delivery: DeliveryPackage | None = None
    escalation_reason: str | None = None
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    completed_at: datetime | None = None


class SoftwareFactoryRunner:
    """Orchestrates PRD → Architecture → DAG → Worktrees → Tests → Repair → Review → Delivery."""

    def __init__(
        self,
        *,
        registry: AgentRegistry | None = None,
        task_executor: TaskExecutorFn | None = None,
        repair_handler: RepairHandlerFn | None = None,
        event_callback: FactoryEventFn | None = None,
        max_repairs: int = 2,
    ) -> None:
        self.registry = registry or build_default_registry()
        self.pm = ProductManagerAgent()
        self.architect = ArchitectAgent()
        self.planner = ProjectPlannerAgent()
        self.debugger = DebuggerAgent()
        self.security_auditor = SecurityAuditorAgent()
        self.code_reviewer = CodeReviewerAgent()
        self.test_runner = FactoryTestRunner()
        self.task_executor = task_executor
        self.repair_handler = repair_handler
        self.event_callback = event_callback
        self.max_repairs = max_repairs

    async def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if self.event_callback is not None:
            await self.event_callback(event_type, payload)

    async def _default_task_executor(
        self,
        task: FactoryTask,
        wt_path: Path,
        prd: ProductRequirementsDoc,
    ) -> None:
        files = build_default_task_file_payload(task, prd)
        for rel_path, content in files.items():
            full = wt_path / rel_path
            full.parent.mkdir(parents=True, exist_ok=True)
            full.write_text(content, encoding="utf-8")

    async def run(
        self,
        *,
        project_name: str,
        request: str,
        workspace_path: Path,
        pause_for_prd_review: bool = False,
        prd_override: ProductRequirementsDoc | None = None,
        include_conflict_demo: bool = False,
        custom_tasks: list[FactoryTask] | None = None,
    ) -> FactoryRunResult:
        workspace = workspace_path.resolve()
        workspace.mkdir(parents=True, exist_ok=True)
        run_id = f"fac_{uuid4().hex[:12]}"

        await self._emit(
            "factory.started",
            {"run_id": run_id, "project_name": project_name, "workspace_path": str(workspace)},
        )

        # Step 5.5 — Product Discovery (PRD)
        prd = prd_override or self.pm.generate_prd(project_name=project_name, request=request)
        doc_dir = workspace / "documentation"
        doc_dir.mkdir(parents=True, exist_ok=True)
        (doc_dir / "PRD.md").write_text(prd.to_markdown(), encoding="utf-8")
        await self._emit("factory.prd_created", {"run_id": run_id, "prd_id": prd.prd_id})

        # Step 5.6 — Architecture Generation & ADRs
        arch = self.architect.generate_architecture(prd)
        (workspace / "ARCHITECTURE.md").write_text(arch.to_markdown(), encoding="utf-8")

        # Step 5.7 — Task Decomposition & Dependency Graph
        raw_tasks = custom_tasks or self.planner.decompose(
            prd,
            arch,
            include_conflict_demo=include_conflict_demo,
        )
        dag = TaskDependencyGraph(raw_tasks)
        classification = dag.classify()
        conflicts = dag.detect_conflicts()

        if pause_for_prd_review and not prd.approved:
            return FactoryRunResult(
                run_id=run_id,
                project_name=project_name,
                request=request,
                workspace_path=str(workspace),
                status="awaiting_prd_review",
                prd=prd,
                architecture=arch,
                tasks=dag.tasks,
                task_classification=classification,
                conflicts=conflicts,
            )

        # Step 5.8 — Isolated Parallel Development via Git Worktrees
        wt_mgr = WorktreeWorkspaceManager(workspace)
        wt_mgr.init_repo()
        wt_mgr.commit_all("docs: add PRD and Architecture specification")

        executor_fn = self.task_executor or self._default_task_executor
        escalation_reason: str | None = None

        try:
            for wave_idx, wave_ids in enumerate(dag.execution_waves(), start=1):
                wave_tasks = [dag.get(tid) for tid in wave_ids if dag.get(tid) is not None]
                # Enforce dependency gate before starting wave
                for t in wave_tasks:
                    dag.mark_status(t.task_id, "running")
                await self._emit(
                    "factory.wave_started",
                    {"run_id": run_id, "wave": wave_idx, "task_ids": wave_ids},
                )

                async def _exec(task: FactoryTask, wt_path: Path) -> None:
                    await executor_fn(task, wt_path, prd)

                wave_results = await wt_mgr.execute_wave_concurrently(
                    wave_tasks,
                    _exec,
                    conflicts=conflicts,
                    run_id=run_id,
                )
                for t in wave_tasks:
                    changed, err, branch = wave_results[t.task_id]
                    if err:
                        dag.mark_status(t.task_id, "failed", error=err, files_changed=changed)
                        escalation_reason = err
                    else:
                        updated = dag.mark_status(t.task_id, "completed", files_changed=changed)
                        dag._tasks[t.task_id] = updated.model_copy(update={"branch_name": branch})
                if escalation_reason:
                    break
        finally:
            # Policy-driven cleanup: only successfully merged worktrees are removed.
            # Failed, conflicted, and cancelled worktrees are retained for inspection.
            wt_mgr.finalize_run(run_id)

        # Step 5.9 — Real Automated Testing
        test_summary = self.test_runner.run_all_applicable(workspace)
        await self._emit(
            "factory.tests_completed",
            {
                "run_id": run_id,
                "all_passed": test_summary.all_passed,
                "total_passed": test_summary.total_passed,
                "total_failed": test_summary.total_failed,
            },
        )

        # Step 5.10 — Debugging & Bounded Repair Loop
        repair_attempts: list[RepairAttempt] = []
        attempt = 0
        while not test_summary.all_passed and attempt < self.max_repairs and self.repair_handler is not None:
            attempt += 1
            failing = next((s for s in test_summary.suites if not s.verified_success), None)
            if failing is None:
                break
            diagnostic = self.debugger.diagnose(failing, workspace)
            fix_summary = await self.repair_handler(diagnostic, workspace, attempt)
            wt_mgr.commit_all(f"fix({diagnostic.assigned_agent}): repair attempt {attempt}")
            test_summary = self.test_runner.run_all_applicable(workspace)
            repair_attempts.append(
                RepairAttempt(
                    attempt_number=attempt,
                    diagnostic=diagnostic,
                    fix_applied=fix_summary,
                    retest_passed=test_summary.all_passed,
                    affected_retest_passed=test_summary.all_passed,
                )
            )
            await self._emit(
                "factory.repair_attempted",
                {"run_id": run_id, "attempt": attempt, "passed": test_summary.all_passed},
            )

        if not test_summary.all_passed and escalation_reason is None:
            escalation_reason = (
                f"Automated tests failed after {len(repair_attempts)} repair attempt(s)."
            )

        # Step 5.11 — Independent Security Audit & Code Review
        security_report = self.security_auditor.audit(workspace)
        code_review = self.code_reviewer.review(workspace, prd, security_report)
        await self._emit(
            "factory.review_completed",
            {
                "run_id": run_id,
                "security_passed": security_report.passed,
                "review_approved": code_review.approved,
            },
        )

        # Step 5.12 — Final Project Delivery Package
        for d in ("source", "tests", "documentation", "deployment", "configuration"):
            (workspace / d).mkdir(parents=True, exist_ok=True)

        api_doc = "# API Documentation\n\n" + "\n".join(
            f"- `{ep.get('method', 'GET')} {ep.get('path', '/')}`: {ep.get('summary', '')}"
            for ep in arch.api_specifications
        ) + "\n"
        test_report = (
            f"# Test Report — {project_name}\n\n"
            f"- **All passed:** {test_summary.all_passed}\n"
            f"- **Passed:** {test_summary.total_passed}\n"
            f"- **Failed:** {test_summary.total_failed}\n"
            f"- **Skipped:** {test_summary.total_skipped}\n"
            f"- **Repair attempts:** {len(repair_attempts)}\n"
        )
        sec_report = (
            f"# Security Report — {project_name}\n\n"
            f"- **Passed:** {security_report.passed}\n"
            f"- **Summary:** {security_report.summary}\n"
            f"- **Findings:** {len(security_report.findings)}\n"
            + (
                "\n"
                + "\n".join(
                    f"- [{f.severity}] `{f.file_path}`: {f.message}"
                    for f in security_report.findings
                )
                if security_report.findings
                else ""
            )
            + "\n"
        )
        readme = (
            f"# {project_name}\n\n{prd.product_overview}\n\n"
            "## Installation\n```bash\npip install -r requirements.txt  # or pytest\n```\n\n"
            "## Run Tests\n```bash\npython -m pytest -q tests\n```\n\n"
            "## Deployment\nBuild the non-root container in `deployment/Dockerfile` after explicit approval.\n"
        )

        (workspace / "API_DOCUMENTATION.md").write_text(api_doc, encoding="utf-8")
        (workspace / "TEST_REPORT.md").write_text(test_report, encoding="utf-8")
        (workspace / "SECURITY_REPORT.md").write_text(sec_report, encoding="utf-8")
        (workspace / "README.md").write_text(readme, encoding="utf-8")
        wt_mgr.commit_all("docs: package final delivery reports and README")

        commits = wt_mgr.commit_history()
        delivery = DeliveryPackage(
            project_name=project_name,
            workspace_path=str(workspace),
            directories=["source/", "tests/", "documentation/", "deployment/", "configuration/"],
            documents=[
                "README.md",
                "ARCHITECTURE.md",
                "API_DOCUMENTATION.md",
                "TEST_REPORT.md",
                "SECURITY_REPORT.md",
            ],
            commit_history=commits,
            summary=(
                f"Delivered {project_name} with {len(dag.tasks)} task(s), "
                f"{test_summary.total_passed} passing test(s), "
                f"security={'passed' if security_report.passed else 'failed'}, "
                f"review={'approved' if code_review.approved else 'blocked'}."
            ),
            dependencies=["python>=3.11", "pytest"],
            install_instructions="Ensure Python 3.11+ and pytest are available in your environment.",
            run_instructions="python -m pytest -q tests",
            deployment_instructions="docker build -f deployment/Dockerfile -t app:preview .",
            known_limitations=[
                "Preview environment uses local/in-memory defaults until production env vars are injected.",
                "Production deployment requires explicit human approval.",
            ],
            preview_ready=bool(test_summary.all_passed and security_report.passed and code_review.approved),
            deployment_approval_required=True,
        )

        if not security_report.passed or not code_review.approved:
            status = "blocked_review"
        elif escalation_reason:
            status = "escalated"
        else:
            status = "completed"

        await self._emit(
            "factory.completed",
            {"run_id": run_id, "project_name": project_name, "status": status},
        )
        return FactoryRunResult(
            run_id=run_id,
            project_name=project_name,
            request=request,
            workspace_path=str(workspace),
            status=status,
            prd=prd,
            architecture=arch,
            tasks=dag.tasks,
            task_classification=classification,
            conflicts=conflicts,
            test_summary=test_summary,
            repair_attempts=repair_attempts,
            security_report=security_report,
            code_review=code_review,
            delivery=delivery,
            escalation_reason=escalation_reason,
            completed_at=datetime.now(UTC),
        )
