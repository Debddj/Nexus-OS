"""Nexus OS — Advanced QA Pipeline (Phase 5.5 Stage 7)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from apps.worker.workflows.artifacts import SecurityAuditReport, TestRunSummary
from apps.worker.workflows.factory_agents import SecurityAuditorAgent
from apps.worker.workflows.language_adapters import detect_project_languages, run_adapter_command
from apps.worker.workflows.testing_runner import FactoryTestRunner


class AdvancedQAReport(BaseModel):
    """Combined real execution QA report covering tests, static analysis, security, and deps."""

    model_config = ConfigDict(extra="forbid")

    all_gates_passed: bool
    unit_tests: TestRunSummary
    static_analysis: list[dict[str, Any]] = Field(default_factory=list)
    security_audit: SecurityAuditReport
    dependency_checks: dict[str, Any] = Field(default_factory=dict)
    detected_languages: list[str] = Field(default_factory=list)


class AdvancedQAPipeline:
    """Runs real tests, static analysis (ruff/tsc/go vet), security scan, and dependency checks."""

    def __init__(self) -> None:
        self.test_runner = FactoryTestRunner()
        self.security = SecurityAuditorAgent()

    def run(self, workspace: Path) -> AdvancedQAReport:
        adapters = detect_project_languages(workspace)
        unit_tests = self.test_runner.run_all_applicable(workspace)

        static_results: list[dict[str, Any]] = []
        for adapter in adapters:
            if adapter.static_analysis_command is not None:
                res = run_adapter_command(workspace, adapter.static_analysis_command, timeout_seconds=60)
                res["language"] = adapter.language
                static_results.append(res)

        security_audit = self.security.audit(workspace)

        dep_checks = {
            "python_manifest": (workspace / "requirements.txt").exists() or (workspace / "pyproject.toml").exists(),
            "js_manifest": (workspace / "package.json").exists(),
            "go_manifest": (workspace / "go.mod").exists(),
            "rust_manifest": (workspace / "Cargo.toml").exists(),
            "java_manifest": (workspace / "pom.xml").exists() or (workspace / "build.gradle").exists(),
        }

        static_ok = all(
            (not r["executed"]) or r["exit_code"] == 0 for r in static_results
        )
        return AdvancedQAReport(
            all_gates_passed=bool(unit_tests.all_passed and security_audit.passed and static_ok),
            unit_tests=unit_tests,
            static_analysis=static_results,
            security_audit=security_audit,
            dependency_checks=dep_checks,
            detected_languages=[a.language for a in adapters],
        )
