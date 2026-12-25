"""Nexus OS — Evaluation-Driven Development Loop (Improvement 2)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class DevEvaluationRecord(BaseModel):
    """All 7 required evaluation-driven development fields per agent execution."""

    model_config = ConfigDict(extra="forbid")

    evaluation_id: str = Field(default_factory=lambda: f"eval_{uuid4().hex[:12]}")
    role: str
    input_request: str
    expected_result: str
    actual_result: Any = None
    evaluation: str
    quality_score: float = Field(ge=0.0, le=1.0)
    identified_deficiencies: list[str] = Field(default_factory=list)
    recovery_recommendation: str = "none"
    passed: bool = True
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


def evaluate_execution(
    *,
    role: str,
    input_request: str,
    expected_result: str,
    actual_result: Any,
    error: str | None = None,
) -> DevEvaluationRecord:
    """Evaluate any agent execution — with specialized checks for architect, qa_engineer, and debugger."""
    deficiencies: list[str] = []
    score = 1.0
    recommendation = "none"
    role_l = role.lower()

    if error:
        deficiencies.append(f"Execution error: {error}")
        return DevEvaluationRecord(
            role=role,
            input_request=input_request,
            expected_result=expected_result,
            actual_result=actual_result,
            evaluation=f"{role} failed to complete requested task.",
            quality_score=0.0,
            identified_deficiencies=deficiencies,
            recovery_recommendation="diagnose_and_retry",
            passed=False,
        )

    if isinstance(actual_result, dict):
        if "architect" in role_l:
            for key in ("system_architecture", "api_specifications", "security_design", "adrs"):
                if not actual_result.get(key):
                    deficiencies.append(f"Missing required architecture section: {key}")
            if deficiencies:
                score = max(0.0, 1.0 - 0.2 * len(deficiencies))
                recommendation = "re_run_architect_with_missing_prd_sections"
        elif "qa" in role_l:
            if actual_result.get("all_passed") is False or int(actual_result.get("total_failed") or 0) > 0:
                deficiencies.append("Automated test suite reported failing tests.")
                score = 0.2
                recommendation = "assign_debugger"
            elif actual_result.get("executed") is False:
                deficiencies.append("Tests were not actually executed.")
                score = 0.0
                recommendation = "execute_real_test_suite"
        elif "debugger" in role_l:
            if actual_result.get("retest_passed") is False:
                deficiencies.append("Patch did not fix the original failure.")
                score = 0.1
                recommendation = "escalate_or_try_alternative_fix"
            if actual_result.get("regressions_introduced"):
                deficiencies.append("Patch introduced regressions in previously passing tests.")
                score = min(score, 0.25)
                recommendation = "revert_and_apply_minimal_patch"
        elif "factory" in role_l:
            factory_status = actual_result.get("status")
            if factory_status is not None and factory_status != "completed":
                deficiencies.append(
                    f"Software factory run ended with status '{factory_status}'."
                )
                score = 0.25
                recommendation = "inspect_failed_tasks_and_recover"

    passed = score >= 0.7 and not deficiencies
    evaluation_msg = (
        f"{role} satisfied expected result."
        if passed
        else f"{role} output has {len(deficiencies)} deficiency(ies)."
    )
    return DevEvaluationRecord(
        role=role,
        input_request=input_request,
        expected_result=expected_result,
        actual_result=actual_result,
        evaluation=evaluation_msg,
        quality_score=round(score, 2),
        identified_deficiencies=deficiencies,
        recovery_recommendation=recommendation,
        passed=passed,
    )
