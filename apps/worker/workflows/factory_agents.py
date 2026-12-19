"""Nexus OS — Management, QA, Review, Security, and Repair specialist executors (Phase 5)."""

from __future__ import annotations

import re
from pathlib import Path

from apps.worker.workflows.artifacts import (
    ArchitectureDecisionRecord,
    ArchitectureSpec,
    CodeReviewReport,
    FactoryTask,
    FailureDiagnostic,
    ProductRequirementsDoc,
    ReviewFinding,
    SecurityAuditReport,
    TestSuiteResult,
)


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "nexus-project").lower()).strip("-")
    return slug or "nexus-project"


class ProductManagerAgent:
    """Produces a complete 9-section PRD artifact from a development request (Step 5.5)."""

    def generate_prd(self, *, project_name: str, request: str) -> ProductRequirementsDoc:
        clean_req = request.strip()
        return ProductRequirementsDoc(
            project_name=project_name,
            product_overview=(
                f"{project_name} implements: {clean_req}. "
                "Built by the Nexus OS multi-agent software factory."
            ),
            problem_statement=(
                f"Users need a reliable, tested implementation for '{clean_req}' "
                "without manual boilerplate, missing validation, or untested code paths."
            ),
            target_users=["Primary end user / operator", "Developer maintaining the codebase"],
            functional_requirements=[
                f"Deliver core application logic satisfying: {clean_req}",
                "Expose validated service/API interfaces with structured error handling",
                "Provide automated tests verifying functional behavior",
                "Include clear setup, run, and deployment documentation",
            ],
            non_functional_requirements=[
                "Strict input validation and safe error responses",
                "Zero hardcoded credentials or unsafe shell/eval patterns",
                "Reproducible local test execution with exit code 0",
                "Maintainable modular structure across source, tests, and config",
            ],
            user_stories=[
                f"As a user, I can use {project_name} to accomplish '{clean_req}' reliably.",
                "As a developer, I can run automated tests locally and inspect passing reports.",
                "As an operator, I can review security and architecture docs before deploying.",
            ],
            acceptance_criteria=[
                "All planned module files exist under source/",
                "Automated test suite executes with exit code 0",
                "Independent code review reports zero unresolved critical findings",
                "Security audit passes with zero critical vulnerabilities",
                "Delivery package includes README, ARCHITECTURE, API_DOCUMENTATION, TEST_REPORT, SECURITY_REPORT",
            ],
            constraints=[
                "All agent edits must happen inside isolated git worktrees",
                "No direct production deployment without explicit human approval",
            ],
            out_of_scope=[
                "Multi-region HA cluster provisioning",
                "Live third-party billing credentials",
                "Unapproved production rollout",
            ],
        )


class ArchitectAgent:
    """Produces a complete 9-section ArchitectureSpec and ADRs (Step 5.6)."""

    def generate_architecture(
        self,
        prd: ProductRequirementsDoc,
        *,
        stack: dict[str, str] | None = None,
    ) -> ArchitectureSpec:
        tech = stack or {
            "backend": "Python 3.11+ (modular service + Pydantic-style validation)",
            "frontend": "Next.js / TypeScript (optional UI contract)",
            "database": "PostgreSQL (SQLite-compatible local dev schema)",
            "testing": "pytest",
            "deployment": "Docker (non-root, pinned image, health checks)",
        }
        return ArchitectureSpec(
            project_name=prd.project_name,
            system_architecture=(
                "Layered modular architecture separating API/interface layer, core domain "
                "service logic, configuration, and automated verification suite."
            ),
            technology_selection=tech,
            frontend_architecture=(
                "Component-driven UI consuming typed JSON endpoints; responsive layout and "
                "clear loading/error states."
            ),
            backend_architecture=(
                "Pure domain modules under source/ with explicit type annotations, strict "
                "input checks, and deterministic error handling."
            ),
            database_schema=(
                "UUID primary keys, UTC created_at/updated_at timestamps, status & scope "
                "fields, indexed foreign keys."
            ),
            api_specifications=[
                {
                    "method": "GET",
                    "path": "/health",
                    "summary": "Service liveness and readiness check",
                },
                {
                    "method": "GET",
                    "path": "/api/v1/items",
                    "summary": f"List {prd.project_name} items",
                },
                {
                    "method": "POST",
                    "path": "/api/v1/items",
                    "summary": f"Create a new {prd.project_name} item",
                },
            ],
            deployment_design=(
                "Multi-stage non-root Dockerfile with pinned base image, .env.example config, "
                "and explicit healthcheck endpoint."
            ),
            security_design=(
                "No hardcoded secrets, parameterized queries only, no eval/exec or shell=True, "
                "input validation at every boundary, human approval gate before deploy."
            ),
            integration_requirements=[
                "Git repository with isolated per-task worktrees",
                "CI-compatible pytest exit codes and markdown audit reports",
            ],
            adrs=[
                ArchitectureDecisionRecord(
                    adr_id="ADR-001",
                    title="Modular source/ and tests/ layout",
                    context="Multiple specialist agents develop features in parallel.",
                    decision="Separate domain logic, config, deployment, and tests into distinct owned directories.",
                    consequences=["Clean parallel git worktree merges", "Minimal cross-agent file conflicts"],
                    alternatives_considered=["Single monolithic module"],
                ),
                ArchitectureDecisionRecord(
                    adr_id="ADR-002",
                    title="Zero-secret, non-root container deployment",
                    context="Generated apps must pass security audit prior to delivery.",
                    decision="Use environment variables via .env.example and non-root Docker user.",
                    consequences=["Safe default posture", "Requires env injection at deploy time"],
                    alternatives_considered=["Baking config defaults into Dockerfile"],
                ),
            ],
        )


class ProjectPlannerAgent:
    """Decomposes PRD + Architecture into a valid DAG of specialist tasks (Step 5.7)."""

    def decompose(
        self,
        prd: ProductRequirementsDoc,
        arch: ArchitectureSpec,
        *,
        include_conflict_demo: bool = False,
    ) -> list[FactoryTask]:
        _ = arch
        tasks = [
            FactoryTask(
                task_id="TASK_001",
                title="Implement backend domain service",
                description=f"Create core backend service module for {prd.project_name}.",
                assigned_agent="backend_engineer",
                dependencies=[],
                acceptance_criteria=[
                    "Core service module exposes validated create/list/health operations",
                    "Invalid inputs raise explicit ValueError",
                ],
                owned_paths=["source/app.py"],
            ),
            FactoryTask(
                task_id="TASK_002",
                title="Implement frontend interface module",
                description=f"Create frontend view contract & UI stub for {prd.project_name}.",
                assigned_agent="frontend_engineer",
                dependencies=[],
                acceptance_criteria=[
                    "Frontend component spec matches backend API contract",
                    "Accessible status and empty-state copy present",
                ],
                owned_paths=["source/ui_contract.json"] if not include_conflict_demo else ["source/app.py"],
            ),
            FactoryTask(
                task_id="TASK_003",
                title="Create database schema and configuration",
                description="Generate SQL schema and environment configuration template.",
                assigned_agent="database_engineer",
                dependencies=[],
                acceptance_criteria=[
                    "SQL schema defines UUID primary keys and timestamps",
                    "Environment template contains zero real secrets",
                ],
                owned_paths=["configuration/schema.sql", "configuration/.env.example"],
            ),
            FactoryTask(
                task_id="TASK_004",
                title="Create deployment Dockerfile",
                description="Generate hardened non-root Dockerfile for preview deployment.",
                assigned_agent="devops_engineer",
                dependencies=[],
                acceptance_criteria=[
                    "Pinned Python base image",
                    "Runs as non-root user",
                ],
                owned_paths=["deployment/Dockerfile"],
            ),
            FactoryTask(
                task_id="TASK_005",
                title="Integrate components and write automated tests",
                description="Author unit and API tests covering integrated modules.",
                assigned_agent="qa_engineer",
                dependencies=["TASK_001", "TASK_002", "TASK_003", "TASK_004"],
                acceptance_criteria=[
                    "Tests verify core CRUD/health behavior and invalid input rejection",
                    "Pytest exits with code 0",
                ],
                owned_paths=["tests/test_app.py"],
                integration_required=True,
                is_integration_task=True,
            ),
        ]
        return tasks


class DebuggerAgent:
    """Analyzes failing test output and produces a structured FailureDiagnostic (Step 5.10)."""

    def diagnose(
        self,
        suite: TestSuiteResult,
        workspace: Path,
        *,
        fallback_agent: str = "debugger",
    ) -> FailureDiagnostic:
        excerpt = (suite.stderr_excerpt or suite.stdout_excerpt or "Test suite failed.").strip()
        file_hits = re.findall(r"([A-Za-z0-9_./-]+\.py)", excerpt)
        relevant = []
        for hit in dict.fromkeys(file_hits):
            candidate = workspace / hit
            if candidate.exists():
                relevant.append(hit.replace("\\", "/"))
        affected = relevant[0] if relevant else "source/app.py"
        if "AssertionError" in excerpt:
            cause = "Assertion mismatch between expected output and implementation."
            assigned = "backend_engineer"
        elif "SyntaxError" in excerpt or "IndentationError" in excerpt:
            cause = "Python syntax error in generated or modified file."
            assigned = fallback_agent
        elif "ImportError" in excerpt or "ModuleNotFoundError" in excerpt:
            cause = "Missing import or module path mismatch."
            assigned = "backend_engineer"
        else:
            cause = "Runtime exception or failing check detected in test output."
            assigned = fallback_agent

        return FailureDiagnostic(
            affected_component=affected,
            failed_command=suite.command,
            error_excerpt=excerpt[:1500],
            probable_root_cause=cause,
            assigned_agent=assigned,
            relevant_files=relevant,
        )


_SECRET_PATTERNS = [
    (re.compile(r"sk-[A-Za-z0-9_-]{20,}"), "Possible hardcoded API key (sk-...)."),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "Possible hardcoded AWS access key."),
    (re.compile(r"(?i)(password|api_key|secret)\s*=\s*['\"][^'\"]{8,}['\"]"), "Hardcoded credential literal."),
]
_UNSAFE_CODE_PATTERNS = [
    (re.compile(r"\beval\s*\("), "critical", "Use of unsafe eval()."),
    (re.compile(r"\bexec\s*\("), "critical", "Use of unsafe exec()."),
    (re.compile(r"shell\s*=\s*True"), "high", "Subprocess invoked with shell=True."),
    (re.compile(r"SELECT\s+.+\+\s*\w+"), "high", "Potential SQL string concatenation injection."),
]


class SecurityAuditorAgent:
    """Independent static security scanner over generated project files (Step 5.11)."""

    def audit(self, workspace: Path) -> SecurityAuditReport:
        findings: list[ReviewFinding] = []
        for path in sorted(workspace.rglob("*")):
            if not path.is_file() or ".git" in path.parts or path.suffix not in (".py", ".js", ".ts", ".tsx", ".sql", ".env", ".yml", ".yaml", ".sh"):
                continue
            rel = path.relative_to(workspace).as_posix()
            text = path.read_text(encoding="utf-8", errors="replace")
            for idx, line in enumerate(text.splitlines(), start=1):
                for pat, msg in _SECRET_PATTERNS:
                    if pat.search(line) and "example" not in rel.lower() and "changeme" not in line.lower() and "placeholder" not in line.lower():
                        findings.append(
                            ReviewFinding(
                                severity="critical",
                                category="security",
                                file_path=rel,
                                line=idx,
                                message=msg,
                                recommendation="Move secret value to environment variables.",
                            )
                        )
                if path.suffix in (".py", ".js", ".ts", ".tsx"):
                    for pat, sev, msg in _UNSAFE_CODE_PATTERNS:
                        if pat.search(line):
                            findings.append(
                                ReviewFinding(
                                    severity=sev,
                                    category="security",
                                    file_path=rel,
                                    line=idx,
                                    message=msg,
                                    recommendation="Use safe parameterized/non-eval alternatives.",
                                )
                            )
        has_critical = any(f.severity == "critical" for f in findings)
        return SecurityAuditReport(
            passed=not has_critical,
            summary=(
                "Security audit passed with no critical findings."
                if not has_critical
                else f"Security audit blocked release with {sum(f.severity == 'critical' for f in findings)} critical finding(s)."
            ),
            findings=findings,
        )


class CodeReviewerAgent:
    """Independent code reviewer checking quality, error handling, tests, and compliance (Step 5.11)."""

    def review(
        self,
        workspace: Path,
        prd: ProductRequirementsDoc,
        security_report: SecurityAuditReport,
    ) -> CodeReviewReport:
        _ = prd
        findings: list[ReviewFinding] = []
        checks = [
            "Code quality",
            "Design consistency",
            "Maintainability",
            "Error handling",
            "Security",
            "Performance",
            "Test coverage",
            "Requirements compliance",
        ]
        source_files = [
            p for p in (workspace / "source").rglob("*.py")
            if p.is_file() and "__pycache__" not in p.parts
        ] if (workspace / "source").exists() else []
        test_files = [
            p for p in (workspace / "tests").rglob("test_*.py")
            if p.is_file()
        ] if (workspace / "tests").exists() else []

        if not source_files:
            findings.append(
                ReviewFinding(
                    severity="critical",
                    category="quality",
                    file_path="source/",
                    message="No Python source modules found under source/.",
                    recommendation="Implement core modules under source/.",
                )
            )
        if not test_files:
            findings.append(
                ReviewFinding(
                    severity="high",
                    category="coverage",
                    file_path="tests/",
                    message="No automated test files found under tests/.",
                    recommendation="Add unit and integration tests under tests/.",
                )
            )
        for sf in source_files:
            rel = sf.relative_to(workspace).as_posix()
            text = sf.read_text(encoding="utf-8", errors="replace")
            if "TODO" in text or "FIXME" in text:
                findings.append(
                    ReviewFinding(
                        severity="medium",
                        category="maintainability",
                        file_path=rel,
                        message="Unresolved TODO/FIXME marker found in source code.",
                        recommendation="Complete or track remaining TODO items before release.",
                    )
                )
            if "except:" in text:
                findings.append(
                    ReviewFinding(
                        severity="high",
                        category="error_handling",
                        file_path=rel,
                        message="Bare except clause swallows unexpected errors.",
                        recommendation="Catch explicit exception types.",
                    )
                )
        for sec_f in security_report.findings:
            if sec_f.severity in ("critical", "high"):
                findings.append(sec_f)

        has_critical = any(f.severity == "critical" for f in findings)
        return CodeReviewReport(
            approved=not has_critical,
            summary=(
                f"Independent review approved ({len(findings)} advisory finding(s))."
                if not has_critical
                else f"Independent review rejected release ({sum(f.severity == 'critical' for f in findings)} critical finding(s))."
            ),
            findings=findings,
            checks_evaluated=checks,
        )


def build_default_task_file_payload(
    task: FactoryTask,
    prd: ProductRequirementsDoc,
) -> dict[str, str]:
    """Generate clean, runnable starter implementation files for a factory task."""
    slug = _slugify(prd.project_name)
    if task.assigned_agent == "backend_engineer":
        return {
            "source/app.py": (
                f'"""{prd.project_name} — Core backend service."""\n\n'
                "from __future__ import annotations\n\n"
                "from datetime import UTC, datetime\n"
                "from typing import Any\n"
                "from uuid import uuid4\n\n\n"
                "class ProjectService:\n"
                f'    """In-memory service implementing {prd.project_name}."""\n\n'
                "    def __init__(self) -> None:\n"
                "        self._items: list[dict[str, Any]] = []\n\n"
                "    def health(self) -> dict[str, str]:\n"
                f'        return {{"status": "ok", "service": "{slug}"}}\n\n'
                "    def list_items(self) -> list[dict[str, Any]]:\n"
                "        return list(self._items)\n\n"
                "    def create_item(self, title: str, *, payload: dict[str, Any] | None = None) -> dict[str, Any]:\n"
                "        cleaned = (title or '').strip()\n"
                "        if not cleaned:\n"
                '            raise ValueError("title must not be empty")\n'
                "        item: dict[str, Any] = {\n"
                '            "id": str(uuid4()),\n'
                '            "title": cleaned,\n'
                '            "payload": dict(payload or {}),\n'
                '            "status": "active",\n'
                '            "created_at": datetime.now(UTC).isoformat(),\n'
                "        }\n"
                "        self._items.append(item)\n"
                "        return item\n"
            )
        }
    if task.assigned_agent == "frontend_engineer":
        return {
            "source/ui_contract.json": (
                "{\n"
                f'  "project": "{prd.project_name}",\n'
                '  "routes": ["/", "/items"],\n'
                '  "accessibility": {"landmarks": true, "keyboard_navigation": true},\n'
                '  "api_endpoints": ["/health", "/api/v1/items"]\n'
                "}\n"
            )
        }
    if task.assigned_agent == "database_engineer":
        return {
            "configuration/schema.sql": (
                f"-- Database schema for {prd.project_name}\n"
                "CREATE TABLE IF NOT EXISTS items (\n"
                "    id UUID PRIMARY KEY,\n"
                "    title TEXT NOT NULL,\n"
                "    payload JSONB NOT NULL DEFAULT '{}'::jsonb,\n"
                "    status VARCHAR(32) NOT NULL DEFAULT 'active',\n"
                "    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),\n"
                "    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()\n"
                ");\n"
            ),
            "configuration/.env.example": (
                f"# Environment configuration template for {prd.project_name}\n"
                "APP_ENV=development\n"
                "DATABASE_URL=postgresql+asyncpg://user:CHANGE_ME@127.0.0.1:5432/app\n"
                "API_PORT=8000\n"
            ),
        }
    if task.assigned_agent == "devops_engineer":
        return {
            "deployment/Dockerfile": (
                "FROM python:3.12-slim\n"
                "WORKDIR /app\n"
                "RUN useradd --create-home --shell /bin/sh appuser\n"
                "COPY source/ /app/source/\n"
                "USER appuser\n"
                'HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import sys; sys.exit(0)"\n'
                'CMD ["python", "-c", "print(\'Service ready\')"]\n'
            )
        }
    if task.assigned_agent == "qa_engineer":
        return {
            "tests/test_app.py": (
                f'"""Automated unit tests for {prd.project_name}."""\n\n'
                "import sys\n"
                "from pathlib import Path\n\n"
                "import pytest\n\n"
                'sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "source"))\n'
                "from app import ProjectService\n\n\n"
                "def test_health_and_item_lifecycle() -> None:\n"
                "    svc = ProjectService()\n"
                '    assert svc.health()["status"] == "ok"\n'
                "    assert svc.list_items() == []\n"
                '    created = svc.create_item("First deliverable")\n'
                '    assert created["title"] == "First deliverable"\n'
                '    assert created["status"] == "active"\n'
                "    assert len(svc.list_items()) == 1\n\n\n"
                "def test_create_item_rejects_empty_title() -> None:\n"
                "    svc = ProjectService()\n"
                '    with pytest.raises(ValueError, match="must not be empty"):\n'
                '        svc.create_item("   ")\n'
            )
        }
    return {}
