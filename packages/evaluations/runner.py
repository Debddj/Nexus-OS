"""Asynchronous BenchmarkRunner executing evaluation suites against any ModelProvider."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from packages.evaluations.evaluators import evaluate_case
from packages.evaluations.models import (
    BenchmarkCategory,
    BenchmarkSuiteResult,
    CategoryScore,
    EvalCase,
    EvalCaseResult,
    utc_now,
)
from packages.evaluations.suite import DEFAULT_BENCHMARK_SUITE, BenchmarkSuite
from packages.provider_adapters.base import ModelProvider, ModelRequest, ModelResponse

if TYPE_CHECKING:
    from packages.model_registry.registry import ModelRegistry


class BenchmarkRunner:
    """Executes curated benchmark suites asynchronously against a ModelProvider or ModelRouter."""

    def __init__(
        self,
        suite: BenchmarkSuite | None = None,
        *,
        concurrency: int = 4,
        registry: ModelRegistry | None = None,
    ) -> None:
        if concurrency < 1:
            raise ValueError("concurrency must be >= 1")
        self.suite = suite or DEFAULT_BENCHMARK_SUITE
        self.concurrency = concurrency
        self.registry = registry

    @staticmethod
    def _build_request(case: EvalCase, model_id: str | None) -> ModelRequest:
        """Convert an EvalCase into a ModelProvider-compatible ModelRequest."""
        response_format: dict[str, Any] | None = None
        if case.expected_schema:
            response_format = {
                "type": "json_schema",
                "json_schema": {
                    "name": case.case_id,
                    "schema": case.expected_schema,
                },
            }

        return ModelRequest(
            model=model_id or "auto",
            prompt=case.prompt,
            system_prompt=case.system_prompt,
            temperature=case.temperature,
            max_tokens=case.max_tokens,
            tools=case.tools or None,
            response_format=response_format,
            metadata={
                "eval_case_id": case.case_id,
                "eval_category": case.category.value,
            },
        )

    async def run_case(
        self,
        provider: ModelProvider | Any,
        case: EvalCase,
        *,
        model_id: str | None = None,
    ) -> tuple[EvalCaseResult, str | None]:
        """Run a single EvalCase against provider and return (EvalCaseResult, resolved_model)."""
        request = self._build_request(case, model_id)
        started = time.perf_counter()
        try:
            response: ModelResponse = await provider.generate(request)
        except Exception as exc:  # noqa: BLE001
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
            return (
                EvalCaseResult(
                    case_id=case.case_id,
                    category=case.category,
                    passed=False,
                    score=0.0,
                    reason=f"Provider execution failed: {type(exc).__name__}: {exc}",
                    latency_ms=elapsed_ms,
                    error=str(exc),
                ),
                None,
            )

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
        latency_ms = float(response.latency_ms) if response.latency_ms > 0.0 else elapsed_ms
        total_tokens = response.total_tokens or (
            response.prompt_tokens + response.completion_tokens
        )

        outcome = evaluate_case(
            case,
            response.content,
            tool_calls=response.tool_calls,
        )
        return (
            EvalCaseResult(
                case_id=case.case_id,
                category=case.category,
                passed=outcome.passed,
                score=round(outcome.score, 4),
                reason=outcome.reason,
                output_preview=response.content[:240],
                latency_ms=round(latency_ms, 3),
                prompt_tokens=response.prompt_tokens,
                completion_tokens=response.completion_tokens,
                total_tokens=total_tokens,
                cost_usd=round(float(response.cost_usd), 8),
                details=outcome.details,
            ),
            response.model,
        )

    async def run(
        self,
        provider: ModelProvider | Any,
        *,
        model_id: str | None = None,
        categories: Iterable[BenchmarkCategory | str] | None = None,
        cases: list[EvalCase] | None = None,
        suite_name: str | None = None,
    ) -> BenchmarkSuiteResult:
        """Execute selected benchmark cases asynchronously and aggregate results."""
        started_at = utc_now()
        selected_cases = (
            list(cases) if cases is not None else self.suite.filter_categories(categories)
        )
        resolved_suite_name = suite_name or self.suite.name

        if not selected_cases:
            return BenchmarkSuiteResult(
                suite_name=resolved_suite_name,
                model_id=model_id or "auto",
                overall_score=0.0,
                passed_cases=0,
                total_cases=0,
                avg_latency_ms=0.0,
                total_tokens=0,
                total_cost_usd=0.0,
                category_scores={},
                case_results=[],
                started_at=started_at,
                completed_at=utc_now(),
            )

        semaphore = asyncio.Semaphore(self.concurrency)

        async def _guarded_run(case: EvalCase) -> tuple[EvalCaseResult, str | None]:
            async with semaphore:
                return await self.run_case(provider, case, model_id=model_id)

        raw_outcomes = await asyncio.gather(*(_guarded_run(case) for case in selected_cases))
        case_results = [item[0] for item in raw_outcomes]
        observed_models = [item[1] for item in raw_outcomes if item[1]]

        effective_model_id = model_id or (observed_models[0] if observed_models else "auto")

        grouped: dict[BenchmarkCategory, list[EvalCaseResult]] = {}
        for result in case_results:
            grouped.setdefault(result.category, []).append(result)

        category_scores: dict[BenchmarkCategory, CategoryScore] = {}
        for category, items in grouped.items():
            count = len(items)
            cat_passed = sum(1 for item in items if item.passed)
            cat_score = round(cat_passed / count, 4)
            cat_avg_latency = round(sum(item.latency_ms for item in items) / count, 3)
            cat_tokens = sum(item.total_tokens for item in items)
            cat_cost = round(sum(item.cost_usd for item in items), 8)
            category_scores[category] = CategoryScore(
                category=category,
                score=cat_score,
                passed_cases=cat_passed,
                total_cases=count,
                avg_latency_ms=cat_avg_latency,
                total_tokens=cat_tokens,
                total_cost_usd=cat_cost,
                case_results=items,
            )
            if self.registry is not None and effective_model_id != "auto":
                self.registry.update_benchmark_score(
                    effective_model_id,
                    category.value,
                    cat_score,
                )

        total_cases = len(case_results)
        passed_cases = sum(1 for item in case_results if item.passed)
        overall_score = round(passed_cases / total_cases, 4)
        avg_latency_ms = round(sum(item.latency_ms for item in case_results) / total_cases, 3)
        total_tokens = sum(item.total_tokens for item in case_results)
        total_cost_usd = round(sum(item.cost_usd for item in case_results), 8)

        return BenchmarkSuiteResult(
            suite_name=resolved_suite_name,
            model_id=effective_model_id,
            overall_score=overall_score,
            passed_cases=passed_cases,
            total_cases=total_cases,
            avg_latency_ms=avg_latency_ms,
            total_tokens=total_tokens,
            total_cost_usd=total_cost_usd,
            category_scores=category_scores,
            case_results=case_results,
            started_at=started_at,
            completed_at=utc_now(),
            metadata={
                "categories": [cat.value for cat in category_scores],
                "observed_models": sorted(set(observed_models)),
            },
        )
