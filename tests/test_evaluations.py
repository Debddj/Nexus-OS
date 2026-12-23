"""Unit tests for Nexus OS Phase 2 Model Benchmarking suite (packages/evaluations)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import pytest

from packages.evaluations import (
    DEFAULT_BENCHMARK_SUITE,
    BenchmarkCategory,
    BenchmarkRunner,
    BenchmarkSuiteResult,
    EvalCase,
    evaluate_case,
    evaluate_structured_output,
)
from packages.model_registry import (
    HealthMonitor,
    ModelConfig,
    ModelRegistry,
    ModelRouter,
)
from packages.provider_adapters.base import (
    ModelProvider,
    ModelRequest,
    ModelResponse,
    ModelStreamChunk,
    ProviderCapabilities,
    ProviderHealth,
    ProviderUnavailableError,
)


class StubModelProvider(ModelProvider):
    """Configurable stub ModelProvider for deterministic benchmark testing."""

    provider_name = "stub"

    def __init__(
        self,
        responses: dict[str, dict[str, Any]],
        *,
        model_id: str = "stub-model-v1",
        raise_for_cases: set[str] | None = None,
    ) -> None:
        self._responses = responses
        self._model_id = model_id
        self._raise_for_cases = raise_for_cases or set()
        self.requests: list[ModelRequest] = []

    async def generate(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        case_id = str(request.metadata.get("eval_case_id", ""))
        if case_id in self._raise_for_cases:
            raise ProviderUnavailableError(f"Simulated outage for {case_id}", provider=self.provider_name)

        payload = self._responses.get(case_id, {})
        prompt_tokens = int(payload.get("prompt_tokens", 100))
        completion_tokens = int(payload.get("completion_tokens", 50))
        total_tokens = int(payload.get("total_tokens", prompt_tokens + completion_tokens))
        return ModelResponse(
            model=request.model if request.model != "auto" else self._model_id,
            provider=self.provider_name,
            content=str(payload.get("content", "")),
            tool_calls=list(payload.get("tool_calls", [])),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            cost_usd=float(payload.get("cost_usd", 0.001)),
            latency_ms=float(payload.get("latency_ms", 120.0)),
        )

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamChunk]:
        yield ModelStreamChunk(model=self._model_id, delta="", is_final=True)

    async def health_check(self) -> ProviderHealth:
        return ProviderHealth(provider=self.provider_name, status="online", latency_ms=5.0)

    async def get_capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider=self.provider_name,
            models=[self._model_id],
            supports_structured_output=True,
            supports_tool_calling=True,
            verified=True,
        )


def _passing_responses() -> dict[str, dict[str, Any]]:
    return {
        "coding_merge_intervals": {
            "content": (
                "```python\n"
                "def merge_intervals(intervals: list[list[int]]) -> list[list[int]]:\n"
                "    if not intervals:\n"
                "        return []\n"
                "    ordered = sorted(intervals, key=lambda x: x[0])\n"
                "    merged = [list(ordered[0])]\n"
                "    for start, end in ordered[1:]:\n"
                "        if start <= merged[-1][1]:\n"
                "            merged[-1][1] = max(merged[-1][1], end)\n"
                "        else:\n"
                "            merged.append([start, end])\n"
                "    return merged\n"
                "```"
            ),
            "prompt_tokens": 120,
            "completion_tokens": 80,
            "cost_usd": 0.002,
            "latency_ms": 100.0,
        },
        "coding_lru_cache_ttl": {
            "content": (
                "def is_balanced(expr: str) -> bool:\n"
                "    pairs = {')': '(', ']': '[', '}': '{'}\n"
                "    opening = set(pairs.values())\n"
                "    stack = []\n"
                "    for ch in expr:\n"
                "        if ch in opening:\n"
                "            stack.append(ch)\n"
                "        elif ch in pairs:\n"
                "            if not stack or stack.pop() != pairs[ch]:\n"
                "                return False\n"
                "    return not stack\n"
            ),
            "prompt_tokens": 110,
            "completion_tokens": 70,
            "cost_usd": 0.002,
            "latency_ms": 140.0,
        },
        "reasoning_rate_scheduling": {
            "content": "4*18*3 + 2*27*3 - 15 = 216 + 162 - 15 = 363.\nFinal Answer: 363",
            "prompt_tokens": 90,
            "completion_tokens": 40,
            "cost_usd": 0.001,
            "latency_ms": 80.0,
        },
        "reasoning_budget_allocation": {
            "content": "120 * (2.5*0.002 + 0.5*0.006) = 120 * 0.008 = 0.96.\nFinal Answer: 0.96",
            "prompt_tokens": 95,
            "completion_tokens": 35,
            "cost_usd": 0.001,
            "latency_ms": 90.0,
        },
        "tool_calling_budget_check": {
            "content": "",
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "check_budget",
                        "arguments": json.dumps(
                            {
                                "scope_type": "agent",
                                "scope_id": "coder-01",
                                "estimated_cost_usd": 1.75,
                            }
                        ),
                    },
                }
            ],
            "prompt_tokens": 150,
            "completion_tokens": 30,
            "cost_usd": 0.0015,
            "latency_ms": 110.0,
        },
        "tool_calling_route_model": {
            "content": json.dumps(
                {
                    "name": "route_model",
                    "arguments": {
                        "task_type": "coding",
                        "min_context_window": 64000,
                        "max_cost_usd": 0.5,
                    },
                }
            ),
            "prompt_tokens": 140,
            "completion_tokens": 35,
            "cost_usd": 0.0015,
            "latency_ms": 130.0,
        },
        "structured_outputs_routing_plan": {
            "content": json.dumps(
                {
                    "selected_model": "gpt-4o-mini",
                    "fallback_chain": ["claude-haiku-3.5"],
                    "estimated_cost_usd": 0.012,
                    "requires_vision": False,
                }
            ),
            "prompt_tokens": 100,
            "completion_tokens": 45,
            "cost_usd": 0.001,
            "latency_ms": 75.0,
        },
        "structured_outputs_incident_report": {
            "content": (
                "```json\n"
                '{"provider": "ollama", "status": "degraded", "error_count": 3, "tags": ["local", "timeout"]}\n'
                "```"
            ),
            "prompt_tokens": 100,
            "completion_tokens": 40,
            "cost_usd": 0.001,
            "latency_ms": 85.0,
        },
        "error_correction_binary_search": {
            "content": (
                "def binary_search(nums: list[int], target: int) -> int:\n"
                "    low, high = 0, len(nums) - 1\n"
                "    while low <= high:\n"
                "        mid = (low + high) // 2\n"
                "        if nums[mid] == target:\n"
                "            return mid\n"
                "        elif nums[mid] < target:\n"
                "            low = mid + 1\n"
                "        else:\n"
                "            high = mid - 1\n"
                "    return -1\n"
            ),
            "prompt_tokens": 160,
            "completion_tokens": 90,
            "cost_usd": 0.0025,
            "latency_ms": 150.0,
        },
        "error_correction_mutable_default": {
            "content": (
                "def aggregate_costs(entries: list[float], ledger: list[float] | None = None) -> tuple[float, list[float]]:\n"
                "    if ledger is None:\n"
                "        ledger = []\n"
                "    for cost in entries:\n"
                "        if cost > 0:\n"
                "            ledger.append(cost)\n"
                "    return round(sum(ledger), 4), ledger\n"
            ),
            "prompt_tokens": 150,
            "completion_tokens": 75,
            "cost_usd": 0.002,
            "latency_ms": 120.0,
        },
        "context_retention_needle_codes": {
            "content": (
                "CRITICAL_OVERRIDE_KEY is NX-9472-OMEGA, "
                "PRIMARY_FAILOVER_REGION is eu-central-2, and BUDGET_CAP_DOLLARS is 482.50."
            ),
            "prompt_tokens": 900,
            "completion_tokens": 30,
            "cost_usd": 0.005,
            "latency_ms": 200.0,
        },
        "context_retention_policy_constraints": {
            "content": (
                "Project codename: Aether-7. Maximum allowed latency: 450ms. "
                "Approved fallback model: claude-sonnet-4."
            ),
            "prompt_tokens": 800,
            "completion_tokens": 25,
            "cost_usd": 0.0045,
            "latency_ms": 160.0,
        },
    }


def _failing_responses() -> dict[str, dict[str, Any]]:
    return {
        "coding_merge_intervals": {
            "content": "def merge_intervals(intervals):\n    return intervals",
            "latency_ms": 50.0,
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "cost_usd": 0.001,
        },
        "coding_lru_cache_ttl": {
            "content": "def is_balanced(expr: str) -> bool\n    return True",  # SyntaxError
            "latency_ms": 50.0,
            "prompt_tokens": 100,
            "completion_tokens": 20,
            "cost_usd": 0.001,
        },
        "reasoning_rate_scheduling": {
            "content": "Final Answer: 999",
            "latency_ms": 50.0,
            "prompt_tokens": 50,
            "completion_tokens": 10,
            "cost_usd": 0.0005,
        },
        "reasoning_budget_allocation": {
            "content": "I cannot calculate that without a calculator.",
            "latency_ms": 50.0,
            "prompt_tokens": 50,
            "completion_tokens": 10,
            "cost_usd": 0.0005,
        },
        "tool_calling_budget_check": {
            "content": "",
            "tool_calls": [
                {
                    "name": "wrong_tool",
                    "arguments": {"scope_type": "agent"},
                }
            ],
            "latency_ms": 50.0,
            "prompt_tokens": 60,
            "completion_tokens": 15,
            "cost_usd": 0.0005,
        },
        "tool_calling_route_model": {
            "content": json.dumps(
                {
                    "name": "route_model",
                    "arguments": {"task_type": "coding"},  # missing required args
                }
            ),
            "latency_ms": 50.0,
            "prompt_tokens": 60,
            "completion_tokens": 15,
            "cost_usd": 0.0005,
        },
        "structured_outputs_routing_plan": {
            "content": "{not valid json",
            "latency_ms": 50.0,
            "prompt_tokens": 50,
            "completion_tokens": 10,
            "cost_usd": 0.0005,
        },
        "structured_outputs_incident_report": {
            "content": json.dumps(
                {
                    "provider": "ollama",
                    "status": "unknown_bad_enum",
                    "error_count": True,  # bool is not integer in JSON Schema
                    "tags": ["only_one"],
                    "extra_field": 123,
                }
            ),
            "latency_ms": 50.0,
            "prompt_tokens": 50,
            "completion_tokens": 20,
            "cost_usd": 0.0005,
        },
        "error_correction_binary_search": {
            # Still has the mutable/off-by-one bug for missing target / single item
            "content": (
                "def binary_search(nums: list[int], target: int) -> int:\n"
                "    return -1\n"
            ),
            "latency_ms": 50.0,
            "prompt_tokens": 80,
            "completion_tokens": 20,
            "cost_usd": 0.001,
        },
        "error_correction_mutable_default": {
            # Keeps the mutable default argument bug
            "content": (
                "def aggregate_costs(entries: list[float], ledger: list[float] = []) -> tuple[float, list[float]]:\n"
                "    for cost in entries:\n"
                "        if cost > 0:\n"
                "            ledger.append(cost)\n"
                "    return round(sum(ledger), 4), ledger\n"
            ),
            "latency_ms": 50.0,
            "prompt_tokens": 80,
            "completion_tokens": 30,
            "cost_usd": 0.001,
        },
        "context_retention_needle_codes": {
            "content": "I could not find the override key or failover region.",
            "latency_ms": 50.0,
            "prompt_tokens": 500,
            "completion_tokens": 15,
            "cost_usd": 0.002,
        },
        "context_retention_policy_constraints": {
            "content": "Codename is Aether-7.",  # Only 1 of 3 facts
            "latency_ms": 50.0,
            "prompt_tokens": 400,
            "completion_tokens": 10,
            "cost_usd": 0.002,
        },
    }


def test_default_suite_covers_all_six_categories() -> None:
    grouped = DEFAULT_BENCHMARK_SUITE.by_category()
    expected_categories = {
        BenchmarkCategory.CODING,
        BenchmarkCategory.REASONING,
        BenchmarkCategory.TOOL_CALLING,
        BenchmarkCategory.STRUCTURED_OUTPUTS,
        BenchmarkCategory.ERROR_CORRECTION,
        BenchmarkCategory.CONTEXT_RETENTION,
    }
    assert set(grouped.keys()) == expected_categories
    for category, cases in grouped.items():
        assert len(cases) >= 2, f"Expected >=2 cases for {category}"


@pytest.mark.asyncio
async def test_benchmark_runner_passing_suite_and_aggregations() -> None:
    responses = _passing_responses()
    provider = StubModelProvider(responses, model_id="gpt-4o-mini")
    registry = ModelRegistry()
    registry.register(
        ModelConfig(
            model_id="gpt-4o-mini",
            provider="openai",
            model_name="gpt-4o-mini",
            litellm_model="openai/gpt-4o-mini",
            capabilities=["coding", "reasoning", "tool_calling", "structured_output"],
            supports_structured_output=True,
        )
    )

    runner = BenchmarkRunner(concurrency=3, registry=registry)
    result = await runner.run(provider, model_id="gpt-4o-mini")

    assert isinstance(result, BenchmarkSuiteResult)
    assert result.suite_name == DEFAULT_BENCHMARK_SUITE.name
    assert result.model_id == "gpt-4o-mini"
    assert result.total_cases == len(DEFAULT_BENCHMARK_SUITE.cases)
    assert result.passed_cases == result.total_cases
    assert result.overall_score == 1.0
    assert len(result.category_scores) == 6

    expected_total_tokens = sum(
        v["prompt_tokens"] + v["completion_tokens"] for v in responses.values()
    )
    expected_total_cost = round(sum(v["cost_usd"] for v in responses.values()), 8)
    expected_avg_latency = round(
        sum(v["latency_ms"] for v in responses.values()) / len(responses), 3
    )

    assert result.total_tokens == expected_total_tokens
    assert result.total_cost_usd == pytest.approx(expected_total_cost, abs=1e-7)
    assert result.avg_latency_ms == pytest.approx(expected_avg_latency, abs=1e-2)

    for category in BenchmarkCategory:
        cat_score = result.category_scores[category]
        assert cat_score.score == 1.0
        assert cat_score.passed_cases == cat_score.total_cases

    updated_model = registry.get("gpt-4o-mini")
    assert updated_model is not None
    assert updated_model.benchmark_scores["coding"] == 1.0
    assert updated_model.benchmark_scores["context_retention"] == 1.0


@pytest.mark.asyncio
async def test_benchmark_runner_failing_outputs_and_partial_scores() -> None:
    provider = StubModelProvider(_failing_responses(), model_id="weak-model")
    runner = BenchmarkRunner()
    result = await runner.run(provider, model_id="weak-model")

    assert result.total_cases == len(DEFAULT_BENCHMARK_SUITE.cases)
    assert result.passed_cases == 0
    assert result.overall_score == 0.0

    for category in BenchmarkCategory:
        assert result.category_scores[category].passed_cases == 0
        assert result.category_scores[category].score == 0.0

    # Partial assertion / fact-recall granularity is preserved on individual EvalCaseResult scores
    by_id = {c.case_id: c for c in result.case_results}
    assert by_id["coding_merge_intervals"].passed is False
    assert by_id["coding_merge_intervals"].score == 0.25
    assert by_id["context_retention_policy_constraints"].passed is False
    assert by_id["context_retention_policy_constraints"].score == pytest.approx(1 / 3, abs=1e-3)


@pytest.mark.asyncio
async def test_benchmark_runner_mixed_pass_fail_and_category_filter() -> None:
    mixed = dict(_passing_responses())
    mixed["reasoning_budget_allocation"] = {
        "content": "Final Answer: 1.50",
        "prompt_tokens": 50,
        "completion_tokens": 20,
        "cost_usd": 0.0005,
        "latency_ms": 60.0,
    }
    provider = StubModelProvider(mixed, model_id="mixed-model")
    runner = BenchmarkRunner()

    result = await runner.run(
        provider,
        model_id="mixed-model",
        categories=[BenchmarkCategory.REASONING, "structured_outputs"],
    )

    assert result.total_cases == 4
    assert result.passed_cases == 3
    assert result.overall_score == pytest.approx(0.75, abs=1e-4)
    assert result.category_scores[BenchmarkCategory.REASONING].score == 0.5
    assert result.category_scores[BenchmarkCategory.STRUCTURED_OUTPUTS].score == 1.0


@pytest.mark.asyncio
async def test_benchmark_runner_handles_provider_exception_gracefully() -> None:
    provider = StubModelProvider(
        _passing_responses(),
        model_id="flaky-model",
        raise_for_cases={"reasoning_rate_scheduling"},
    )
    runner = BenchmarkRunner()
    result = await runner.run(
        provider,
        model_id="flaky-model",
        categories=[BenchmarkCategory.REASONING],
    )

    assert result.total_cases == 2
    assert result.passed_cases == 1
    assert result.overall_score == 0.5
    failed_case = next(c for c in result.case_results if c.case_id == "reasoning_rate_scheduling")
    assert failed_case.passed is False
    assert failed_case.error is not None
    assert "Simulated outage" in failed_case.error


@pytest.mark.asyncio
async def test_benchmark_runner_accepts_model_router() -> None:
    registry = ModelRegistry()
    registry.register(
        ModelConfig(
            model_id="claude-sonnet-4",
            provider="anthropic",
            model_name="claude-sonnet-4",
            litellm_model="anthropic/claude-sonnet-4",
            capabilities=["coding", "reasoning", "tool_calling", "structured_output"],
            supports_structured_output=True,
        )
    )
    health_monitor = HealthMonitor()
    gateway = StubModelProvider(_passing_responses(), model_id="claude-sonnet-4")
    router = ModelRouter(registry=registry, health_monitor=health_monitor, gateway=gateway)

    runner = BenchmarkRunner(registry=registry)
    result = await runner.run(
        router,
        model_id="claude-sonnet-4",
        categories=[BenchmarkCategory.CODING, BenchmarkCategory.TOOL_CALLING],
    )

    assert result.total_cases == 4
    assert result.passed_cases == 4
    assert result.overall_score == 1.0


def test_structured_output_schema_validation_edge_cases() -> None:
    case = EvalCase(
        case_id="schema_edge",
        category=BenchmarkCategory.STRUCTURED_OUTPUTS,
        prompt="Return user JSON",
        expected_schema={
            "type": "object",
            "required": ["name", "age", "roles"],
            "properties": {
                "name": {"type": "string", "minLength": 2},
                "age": {"type": "integer", "minimum": 18, "maximum": 120},
                "roles": {
                    "type": "array",
                    "minItems": 1,
                    "uniqueItems": True,
                    "items": {"type": "string", "enum": ["admin", "user", "viewer"]},
                },
            },
            "additionalProperties": False,
        },
    )

    valid = evaluate_structured_output(
        case,
        '{"name": "Alice", "age": 30, "roles": ["admin", "viewer"]}',
    )
    assert valid.passed is True
    assert valid.score == 1.0

    invalid_bool_int = evaluate_structured_output(
        case,
        '{"name": "Alice", "age": true, "roles": ["admin"]}',
    )
    assert invalid_bool_int.passed is False

    invalid_extra = evaluate_structured_output(
        case,
        '{"name": "Alice", "age": 30, "roles": ["admin"], "extra": 1}',
    )
    assert invalid_extra.passed is False


def test_coding_evaluator_blocks_unsafe_imports_and_builtins() -> None:
    case = EvalCase(
        case_id="safe_code",
        category=BenchmarkCategory.CODING,
        prompt="Write add(a, b)",
        expected="add",
        test_assertions=["assert add(1, 2) == 3"],
    )

    unsafe_import = evaluate_case(
        case,
        "import os\ndef add(a, b):\n    return a + b\n",
    )
    assert unsafe_import.passed is False
    assert "Disallowed import" in unsafe_import.reason

    unsafe_call = evaluate_case(
        case,
        "def add(a, b):\n    return eval('a + b')\n",
    )
    assert unsafe_call.passed is False
    assert "Disallowed call" in unsafe_call.reason
