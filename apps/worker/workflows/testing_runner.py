"""Nexus OS — Real subprocess automated test runner (Phase 5 Step 5.9)."""

from __future__ import annotations

import re
import subprocess
import sys
import time
from pathlib import Path

from apps.worker.workflows.artifacts import TestCategory, TestRunSummary, TestSuiteResult


def _parse_pytest_counts(output: str) -> tuple[int, int, int]:
    passed = failed = skipped = 0
    m_pass = re.search(r"(\d+)\s+passed", output)
    m_fail = re.search(r"(\d+)\s+failed", output)
    m_err = re.search(r"(\d+)\s+error", output)
    m_skip = re.search(r"(\d+)\s+skipped", output)
    if m_pass:
        passed = int(m_pass.group(1))
    if m_fail:
        failed += int(m_fail.group(1))
    if m_err:
        failed += int(m_err.group(1))
    if m_skip:
        skipped = int(m_skip.group(1))
    return passed, failed, skipped


class FactoryTestRunner:
    """Executes real project tests, inspects actual exit codes, and parses results."""

    def run_pytest(
        self,
        workspace: Path,
        *,
        target: str = "tests",
        category: TestCategory = TestCategory.UNIT,
        timeout_seconds: int = 120,
    ) -> TestSuiteResult:
        cmd = [sys.executable, "-m", "pytest", "-q", target]
        cmd_str = " ".join(cmd)
        target_path = workspace / target
        if not target_path.exists():
            return TestSuiteResult(
                category=category,
                command=cmd_str,
                exit_code=5,
                stderr_excerpt=f"Test target '{target}' does not exist in workspace.",
                verified_success=False,
                executed=False,
            )

        start = time.monotonic()
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(workspace),
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
            duration_ms = int((time.monotonic() - start) * 1000)
            combined = f"{proc.stdout}\n{proc.stderr}"
            passed, failed, skipped = _parse_pytest_counts(combined)
            return TestSuiteResult(
                category=category,
                command=cmd_str,
                exit_code=proc.returncode,
                passed=passed,
                failed=failed,
                skipped=skipped,
                duration_ms=duration_ms,
                stdout_excerpt=proc.stdout[-2000:],
                stderr_excerpt=proc.stderr[-2000:],
                verified_success=(proc.returncode == 0 and failed == 0 and passed > 0),
                executed=True,
            )
        except subprocess.TimeoutExpired:
            duration_ms = int((time.monotonic() - start) * 1000)
            return TestSuiteResult(
                category=category,
                command=cmd_str,
                exit_code=124,
                duration_ms=duration_ms,
                stderr_excerpt=f"Test execution timed out after {timeout_seconds}s.",
                verified_success=False,
                executed=True,
            )

    def run_all_applicable(self, workspace: Path) -> TestRunSummary:
        suites: list[TestSuiteResult] = []
        if (workspace / "tests").exists():
            suites.append(self.run_pytest(workspace, target="tests", category=TestCategory.UNIT))

        total_passed = sum(s.passed for s in suites)
        total_failed = sum(s.failed for s in suites)
        total_skipped = sum(s.skipped for s in suites)
        all_passed = bool(suites) and all(s.verified_success for s in suites)
        return TestRunSummary(
            all_passed=all_passed,
            total_passed=total_passed,
            total_failed=total_failed,
            total_skipped=total_skipped,
            suites=suites,
        )
