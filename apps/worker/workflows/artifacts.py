"""Nexus OS — Structured artifacts for Phase 5 Software Development Factory (Steps 5.5–5.12)."""

from __future__ import annotations

from collections import deque
from datetime import UTC, datetime
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:10]}"


# ── Step 5.5: Product Requirements Document ───────────────────────────────────
class ProductRequirementsDoc(BaseModel):
    """Structured PRD containing all 9 required discovery sections."""

    model_config = ConfigDict(extra="forbid")

    prd_id: str = Field(default_factory=lambda: _new_id("prd"))
    project_name: str
    product_overview: str
    problem_statement: str
    target_users: list[str]
    functional_requirements: list[str]
    non_functional_requirements: list[str]
    user_stories: list[str]
    acceptance_criteria: list[str]
    constraints: list[str]
    out_of_scope: list[str]
    approved: bool = False
    created_at: datetime = Field(default_factory=_utc_now)

    def to_markdown(self) -> str:
        def _bullets(items: list[str]) -> str:
            return "\n".join(f"- {item}" for item in items) if items else "- None specified"

        return (
            f"# PRD: {self.project_name}\n\n"
            f"## 1. Product Overview\n{self.product_overview}\n\n"
            f"## 2. Problem Statement\n{self.problem_statement}\n\n"
            f"## 3. Target Users\n{_bullets(self.target_users)}\n\n"
            f"## 4. Functional Requirements\n{_bullets(self.functional_requirements)}\n\n"
            f"## 5. Non-Functional Requirements\n{_bullets(self.non_functional_requirements)}\n\n"
            f"## 6. User Stories\n{_bullets(self.user_stories)}\n\n"
            f"## 7. Acceptance Criteria\n{_bullets(self.acceptance_criteria)}\n\n"
            f"## 8. Constraints\n{_bullets(self.constraints)}\n\n"
            f"## 9. Out-of-Scope Features\n{_bullets(self.out_of_scope)}\n"
        )


# ── Step 5.6: Architecture & ADRs ─────────────────────────────────────────────
class ArchitectureDecisionRecord(BaseModel):
    """Single Architecture Decision Record capturing context, decision, and consequences."""

    model_config = ConfigDict(extra="forbid")

    adr_id: str
    title: str
    status: str = "accepted"  # proposed | accepted | superseded
    context: str
    decision: str
    consequences: list[str] = Field(default_factory=list)
    alternatives_considered: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=_utc_now)


class ArchitectureSpec(BaseModel):
    """Complete technical architecture specification with ADRs (Step 5.6)."""

    model_config = ConfigDict(extra="forbid")

    architecture_id: str = Field(default_factory=lambda: _new_id("arch"))
    project_name: str
    system_architecture: str
    technology_selection: dict[str, str]
    frontend_architecture: str
    backend_architecture: str
    database_schema: str
    api_specifications: list[dict[str, Any]]
    deployment_design: str
    security_design: str
    integration_requirements: list[str]
    adrs: list[ArchitectureDecisionRecord] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=_utc_now)

    def to_markdown(self) -> str:
        tech = "\n".join(f"- **{k}:** {v}" for k, v in self.technology_selection.items())
        apis = "\n".join(
            f"- `{ep.get('method', 'GET')} {ep.get('path', '/')}` — {ep.get('summary', '')}"
            for ep in self.api_specifications
        )
        integrations = "\n".join(f"- {item}" for item in self.integration_requirements)
        adrs_md = "\n\n".join(
            f"### {adr.adr_id}: {adr.title} ({adr.status})\n"
            f"- **Context:** {adr.context}\n"
            f"- **Decision:** {adr.decision}\n"
            f"- **Consequences:** {'; '.join(adr.consequences) or 'None'}"
            for adr in self.adrs
        )
        return (
            f"# Architecture: {self.project_name}\n\n"
            f"## System Architecture\n{self.system_architecture}\n\n"
            f"## Technology Selection\n{tech}\n\n"
            f"## Frontend Architecture\n{self.frontend_architecture}\n\n"
            f"## Backend Architecture\n{self.backend_architecture}\n\n"
            f"## Database Schema\n{self.database_schema}\n\n"
            f"## API Specifications\n{apis}\n\n"
            f"## Deployment Design\n{self.deployment_design}\n\n"
            f"## Security Design\n{self.security_design}\n\n"
            f"## Integration Requirements\n{integrations}\n\n"
            f"## Architecture Decision Records (ADRs)\n{adrs_md}\n"
        )


# ── Step 5.7: Task Decomposition & Dependency Graph ───────────────────────────
class FactoryTask(BaseModel):
    """Executable task inside the Software Factory DAG (Step 5.7)."""

    model_config = ConfigDict(extra="forbid")

    task_id: str
    title: str
    description: str
    assigned_agent: str
    dependencies: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    owned_paths: list[str] = Field(default_factory=list)
    status: str = "pending"  # pending | ready | running | completed | failed | blocked
    worktree_path: str | None = None
    branch_name: str | None = None
    integration_required: bool = False
    is_integration_task: bool = False
    error: str | None = None
    files_changed: list[str] = Field(default_factory=list)


class FileConflict(BaseModel):
    """Detected file ownership overlap between two parallel tasks (Step 5.8)."""

    model_config = ConfigDict(extra="forbid")

    path: str
    task_ids: list[str]
    resolution_task_id: str | None = None


class TaskDependencyGraph:
    """DAG dependency manager preventing dependent execution before prerequisites complete."""

    def __init__(self, tasks: list[FactoryTask]) -> None:
        self._tasks: dict[str, FactoryTask] = {t.task_id: t for t in tasks}
        self._validate_dag()

    @property
    def tasks(self) -> list[FactoryTask]:
        return list(self._tasks.values())

    def get(self, task_id: str) -> FactoryTask | None:
        return self._tasks.get(task_id)

    def _validate_dag(self) -> None:
        for task in self._tasks.values():
            for dep in task.dependencies:
                if dep not in self._tasks:
                    raise ValueError(
                        f"Task '{task.task_id}' depends on unknown task '{dep}'."
                    )
        # Kahn's topological cycle check
        in_degree = {tid: len(t.dependencies) for tid, t in self._tasks.items()}
        queue = deque(tid for tid, deg in in_degree.items() if deg == 0)
        visited = 0
        while queue:
            cur = queue.popleft()
            visited += 1
            for t in self._tasks.values():
                if cur in t.dependencies:
                    in_degree[t.task_id] -= 1
                    if in_degree[t.task_id] == 0:
                        queue.append(t.task_id)
        if visited != len(self._tasks):
            raise ValueError("Task dependency graph contains a cycle.")

    def independent_tasks(self) -> list[FactoryTask]:
        return [t for t in self._tasks.values() if not t.dependencies]

    def sequential_tasks(self) -> list[FactoryTask]:
        return [t for t in self._tasks.values() if t.dependencies]

    def ready_tasks(self) -> list[FactoryTask]:
        """Tasks whose prerequisites are ALL completed and are still pending."""
        ready: list[FactoryTask] = []
        for task in self._tasks.values():
            if task.status != "pending":
                continue
            if all(self._tasks[d].status == "completed" for d in task.dependencies):
                ready.append(task)
        return ready

    def blocked_tasks(self) -> list[FactoryTask]:
        """Pending tasks with at least one incomplete or failed dependency."""
        blocked: list[FactoryTask] = []
        for task in self._tasks.values():
            if task.status != "pending":
                continue
            if any(self._tasks[d].status != "completed" for d in task.dependencies):
                blocked.append(task)
        return blocked

    def can_start(self, task_id: str) -> bool:
        task = self._tasks.get(task_id)
        if task is None or task.status not in ("pending", "ready"):
            return False
        return all(self._tasks[d].status == "completed" for d in task.dependencies)

    def mark_status(
        self,
        task_id: str,
        status: str,
        *,
        error: str | None = None,
        files_changed: list[str] | None = None,
    ) -> FactoryTask:
        task = self._tasks[task_id]
        if status == "running" and not self.can_start(task_id):
            incomplete = [d for d in task.dependencies if self._tasks[d].status != "completed"]
            raise RuntimeError(
                f"Cannot start '{task_id}' before prerequisites complete: {incomplete}"
            )
        updated = task.model_copy(
            update={
                "status": status,
                "error": error,
                "files_changed": files_changed if files_changed is not None else task.files_changed,
            }
        )
        self._tasks[task_id] = updated
        return updated

    def execution_waves(self) -> list[list[str]]:
        """Compute topological parallel execution waves."""
        remaining = {tid: set(t.dependencies) for tid, t in self._tasks.items()}
        waves: list[list[str]] = []
        while remaining:
            wave = sorted(tid for tid, deps in remaining.items() if not deps)
            if not wave:
                raise ValueError("Task dependency graph contains a cycle.")
            waves.append(wave)
            for tid in wave:
                remaining.pop(tid)
            for deps in remaining.values():
                deps.difference_update(wave)
        return waves

    def detect_conflicts(self) -> list[FileConflict]:
        """Detect overlapping owned_paths among tasks that could execute in parallel."""
        conflicts: list[FileConflict] = []
        for wave in self.execution_waves():
            if len(wave) < 2:
                continue
            path_map: dict[str, list[str]] = {}
            for tid in wave:
                for p in self._tasks[tid].owned_paths:
                    norm = p.replace("\\", "/").strip("/")
                    path_map.setdefault(norm, []).append(tid)
            for path, tids in sorted(path_map.items()):
                if len(tids) > 1:
                    conflicts.append(FileConflict(path=path, task_ids=tids))
        return conflicts

    def classify(self) -> dict[str, list[str]]:
        """Return classification summary of the task graph."""
        conflicts = self.detect_conflicts()
        integration = [t.task_id for t in self._tasks.values() if t.integration_required or t.is_integration_task]
        waves = self.execution_waves()
        parallel = [tid for w in waves if len(w) > 1 for tid in w]
        return {
            "independent": [t.task_id for t in self.independent_tasks()],
            "sequential": [t.task_id for t in self.sequential_tasks()],
            "parallel": parallel,
            "blocked": [t.task_id for t in self.blocked_tasks()],
            "integration": integration,
            "conflicting_paths": [c.path for c in conflicts],
        }


# ── Step 5.9: Automated Testing ───────────────────────────────────────────────
class TestCategory(str, Enum):
    UNIT = "unit"
    INTEGRATION = "integration"
    API = "api"
    FRONTEND = "frontend"
    E2E = "e2e"
    SECURITY = "security"
    PERFORMANCE = "performance"


class TestSuiteResult(BaseModel):
    """Real subprocess execution outcome for a single test suite."""

    model_config = ConfigDict(extra="forbid")

    category: TestCategory
    command: str
    exit_code: int
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    duration_ms: int = 0
    stdout_excerpt: str = ""
    stderr_excerpt: str = ""
    verified_success: bool = False
    executed: bool = True


class TestRunSummary(BaseModel):
    """Aggregated outcome across executed test suites."""

    model_config = ConfigDict(extra="forbid")

    all_passed: bool
    total_passed: int = 0
    total_failed: int = 0
    total_skipped: int = 0
    suites: list[TestSuiteResult] = Field(default_factory=list)


# ── Step 5.10: Debugging & Repair ─────────────────────────────────────────────
class FailureDiagnostic(BaseModel):
    model_config = ConfigDict(extra="forbid")

    affected_component: str
    failed_command: str
    error_excerpt: str
    probable_root_cause: str
    assigned_agent: str
    relevant_files: list[str] = Field(default_factory=list)


class RepairAttempt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attempt_number: int
    diagnostic: FailureDiagnostic
    fix_applied: str
    retest_passed: bool
    affected_retest_passed: bool = True


# ── Step 5.11: Independent Code Review & Security Audit ───────────────────────
class ReviewFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    finding_id: str = Field(default_factory=lambda: _new_id("fnd"))
    severity: str  # critical | high | medium | low | info
    category: str  # quality | maintainability | error_handling | security | performance | coverage
    file_path: str
    line: int | None = None
    message: str
    recommendation: str


class CodeReviewReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reviewer_agent: str = "code_reviewer"
    approved: bool
    summary: str
    findings: list[ReviewFinding] = Field(default_factory=list)
    checks_evaluated: list[str] = Field(default_factory=list)


class SecurityAuditReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    auditor_agent: str = "security_auditor"
    passed: bool
    summary: str
    findings: list[ReviewFinding] = Field(default_factory=list)


# ── Step 5.12: Final Project Delivery ─────────────────────────────────────────
class DeliveryPackage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_name: str
    workspace_path: str
    directories: list[str]
    documents: list[str]
    commit_history: list[str] = Field(default_factory=list)
    summary: str
    dependencies: list[str] = Field(default_factory=list)
    install_instructions: str
    run_instructions: str
    deployment_instructions: str
    known_limitations: list[str] = Field(default_factory=list)
    preview_ready: bool = True
    preview_url: str | None = None
    deployment_approval_required: bool = True
    created_at: datetime = Field(default_factory=_utc_now)
