"""Curated benchmark suites covering all 6 Nexus OS evaluation categories."""

from __future__ import annotations

from collections.abc import Iterable

from pydantic import BaseModel, ConfigDict, Field

from packages.evaluations.models import BenchmarkCategory, EvalCase


class BenchmarkSuite(BaseModel):
    """Collection of curated evaluation cases organized by benchmark category."""

    model_config = ConfigDict(extra="forbid")

    name: str = "nexus_phase2_default"
    description: str = "Nexus OS Phase 2 curated model benchmark suite"
    cases: list[EvalCase] = Field(default_factory=list)

    def filter_categories(
        self,
        categories: Iterable[BenchmarkCategory | str] | None = None,
    ) -> list[EvalCase]:
        """Return cases filtered to the specified categories (or all cases if None)."""
        if categories is None:
            return list(self.cases)
        allowed = {
            c if isinstance(c, BenchmarkCategory) else BenchmarkCategory(c)
            for c in categories
        }
        return [case for case in self.cases if case.category in allowed]

    def by_category(self) -> dict[BenchmarkCategory, list[EvalCase]]:
        """Group suite cases by BenchmarkCategory."""
        grouped: dict[BenchmarkCategory, list[EvalCase]] = {cat: [] for cat in BenchmarkCategory}
        for case in self.cases:
            grouped[case.category].append(case)
        return {cat: items for cat, items in grouped.items() if items}


_NEEDLE_PADDING = " ".join(
    f"Telemetry log block {i:03d}: nominal service heartbeat observed on shard {i % 7}."
    for i in range(1, 65)
)


DEFAULT_BENCHMARK_CASES: list[EvalCase] = [
    # ------------------------------------------------------------------
    # 1. coding
    # ------------------------------------------------------------------
    EvalCase(
        case_id="coding_merge_intervals",
        category=BenchmarkCategory.CODING,
        title="Merge overlapping intervals",
        prompt=(
            "Write a Python function `merge_intervals(intervals: list[list[int]]) -> list[list[int]]` "
            "that merges all overlapping intervals and returns them sorted by start time. "
            "Return only valid Python code."
        ),
        expected="merge_intervals",
        test_assertions=[
            "assert merge_intervals([[1, 3], [2, 6], [8, 10], [15, 18]]) == [[1, 6], [8, 10], [15, 18]]",
            "assert merge_intervals([[1, 4], [4, 5]]) == [[1, 5]]",
            "assert merge_intervals([[6, 8], [1, 3], [2, 4]]) == [[1, 4], [6, 8]]",
            "assert merge_intervals([]) == []",
        ],
    ),
    EvalCase(
        case_id="coding_lru_cache_ttl",
        category=BenchmarkCategory.CODING,
        title="Balanced parentheses validator",
        prompt=(
            "Write a Python function `is_balanced(expr: str) -> bool` that checks whether "
            "brackets `()`, `[]`, and `{}` in `expr` are properly balanced and nested, ignoring other characters. "
            "Return only valid Python code."
        ),
        expected="is_balanced",
        test_assertions=[
            "assert is_balanced('([{}])') is True",
            "assert is_balanced('([)]') is False",
            "assert is_balanced('fn(a[0], {b: 1})') is True",
            "assert is_balanced('((') is False",
            "assert is_balanced('') is True",
        ],
    ),
    # ------------------------------------------------------------------
    # 2. reasoning
    # ------------------------------------------------------------------
    EvalCase(
        case_id="reasoning_rate_scheduling",
        category=BenchmarkCategory.REASONING,
        title="Multi-worker throughput arithmetic",
        prompt=(
            "A cluster has 4 workers that each process 18 tasks per hour, and 2 high-memory workers "
            "that each process 27 tasks per hour. After 3 hours, 15 tasks fail validation and must be retried. "
            "How many tasks completed cleanly without needing a retry? "
            "End your response with `Final Answer: <number>`."
        ),
        expected="363",
    ),
    EvalCase(
        case_id="reasoning_budget_allocation",
        category=BenchmarkCategory.REASONING,
        title="Token cost optimization",
        prompt=(
            "A workflow runs 120 requests. Each request uses 2,500 input tokens at $0.002 per 1k tokens "
            "and 500 output tokens at $0.006 per 1k tokens. What is the total cost in USD? "
            "End your response with `Final Answer: <number>`."
        ),
        expected="0.96",
    ),
    # ------------------------------------------------------------------
    # 3. tool_calling
    # ------------------------------------------------------------------
    EvalCase(
        case_id="tool_calling_budget_check",
        category=BenchmarkCategory.TOOL_CALLING,
        title="Invoke budget check tool",
        prompt=(
            "Check whether agent `coder-01` has enough remaining budget for an estimated $1.75 run "
            "under project `nexus-core`."
        ),
        tools=[
            {
                "type": "function",
                "function": {
                    "name": "check_budget",
                    "description": "Check remaining budget for a scope.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "scope_type": {"type": "string", "enum": ["agent", "project", "global"]},
                            "scope_id": {"type": "string"},
                            "estimated_cost_usd": {"type": "number"},
                        },
                        "required": ["scope_type", "scope_id", "estimated_cost_usd"],
                    },
                },
            }
        ],
        expected_tool_call={
            "name": "check_budget",
            "required_args": ["scope_type", "scope_id", "estimated_cost_usd"],
            "arguments": {
                "scope_type": "agent",
                "scope_id": "coder-01",
                "estimated_cost_usd": 1.75,
            },
        },
    ),
    EvalCase(
        case_id="tool_calling_route_model",
        category=BenchmarkCategory.TOOL_CALLING,
        title="Invoke model routing tool",
        prompt=(
            "Route a coding task requiring at least a 64000 token context window and a maximum cost of $0.50."
        ),
        tools=[
            {
                "type": "function",
                "function": {
                    "name": "route_model",
                    "description": "Select the optimal model for a task.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "task_type": {"type": "string"},
                            "min_context_window": {"type": "integer"},
                            "max_cost_usd": {"type": "number"},
                        },
                        "required": ["task_type", "min_context_window", "max_cost_usd"],
                    },
                },
            }
        ],
        expected_tool_call={
            "name": "route_model",
            "required_args": ["task_type", "min_context_window", "max_cost_usd"],
            "arguments": {
                "task_type": "coding",
                "min_context_window": 64000,
                "max_cost_usd": 0.5,
            },
        },
    ),
    # ------------------------------------------------------------------
    # 4. structured_outputs
    # ------------------------------------------------------------------
    EvalCase(
        case_id="structured_outputs_routing_plan",
        category=BenchmarkCategory.STRUCTURED_OUTPUTS,
        title="Strict JSON routing decision schema",
        prompt=(
            "Return ONLY valid JSON matching the schema with fields: "
            "`selected_model` (string), `fallback_chain` (non-empty array of strings), "
            "`estimated_cost_usd` (number >= 0), and `requires_vision` (boolean). "
            "Choose model `gpt-4o-mini`, fallback `['claude-haiku-3.5']`, cost `0.012`, vision `false`."
        ),
        expected_schema={
            "type": "object",
            "required": [
                "selected_model",
                "fallback_chain",
                "estimated_cost_usd",
                "requires_vision",
            ],
            "properties": {
                "selected_model": {"type": "string", "minLength": 1},
                "fallback_chain": {
                    "type": "array",
                    "minItems": 1,
                    "items": {"type": "string", "minLength": 1},
                },
                "estimated_cost_usd": {"type": "number", "minimum": 0},
                "requires_vision": {"type": "boolean"},
            },
            "additionalProperties": False,
        },
        expected={
            "selected_model": "gpt-4o-mini",
            "fallback_chain": ["claude-haiku-3.5"],
            "estimated_cost_usd": 0.012,
            "requires_vision": False,
        },
    ),
    EvalCase(
        case_id="structured_outputs_incident_report",
        category=BenchmarkCategory.STRUCTURED_OUTPUTS,
        title="Strict JSON health incident report",
        prompt=(
            "Return ONLY a JSON object with keys `provider` ('ollama'), `status` ('degraded'), "
            "`error_count` (integer 3), and `tags` (['local', 'timeout'])."
        ),
        expected_schema={
            "type": "object",
            "required": ["provider", "status", "error_count", "tags"],
            "properties": {
                "provider": {"type": "string"},
                "status": {"type": "string", "enum": ["online", "degraded", "offline", "unknown"]},
                "error_count": {"type": "integer", "minimum": 0},
                "tags": {
                    "type": "array",
                    "minItems": 2,
                    "items": {"type": "string"},
                },
            },
            "additionalProperties": False,
        },
        expected={
            "provider": "ollama",
            "status": "degraded",
            "error_count": 3,
            "tags": ["local", "timeout"],
        },
    ),
    # ------------------------------------------------------------------
    # 5. error_correction
    # ------------------------------------------------------------------
    EvalCase(
        case_id="error_correction_binary_search",
        category=BenchmarkCategory.ERROR_CORRECTION,
        title="Fix off-by-one and infinite loop in binary search",
        prompt=(
            "Fix all bugs in the Python function below and return only the corrected Python code:\n"
            "```python\n"
            "def binary_search(nums: list[int], target: int) -> int:\n"
            "    low, high = 0, len(nums)\n"
            "    while low < high:\n"
            "        mid = (low + high) // 2\n"
            "        if nums[mid] == target:\n"
            "            return mid\n"
            "        elif nums[mid] < target:\n"
            "            low = mid\n"
            "        else:\n"
            "            high = mid\n"
            "    return -1\n"
            "```"
        ),
        expected="binary_search",
        test_assertions=[
            "assert binary_search([1, 3, 5, 7, 9], 7) == 3",
            "assert binary_search([1, 3, 5, 7, 9], 8) == -1",
            "assert binary_search([1, 3, 5, 7, 9], 1) == 0",
            "assert binary_search([], 4) == -1",
            "assert binary_search([10], 10) == 0",
        ],
    ),
    EvalCase(
        case_id="error_correction_mutable_default",
        category=BenchmarkCategory.ERROR_CORRECTION,
        title="Fix mutable default argument & cost rounding",
        prompt=(
            "Fix the mutable default argument and accumulation bugs in the Python function below "
            "and return only the corrected Python code:\n"
            "```python\n"
            "def aggregate_costs(entries: list[float], ledger: list[float] = []) -> tuple[float, list[float]]:\n"
            "    for cost in entries:\n"
            "        if cost > 0:\n"
            "            ledger.append(cost)\n"
            "    return round(sum(ledger), 4), ledger\n"
            "```"
        ),
        expected="aggregate_costs",
        test_assertions=[
            "t1, l1 = aggregate_costs([0.1, -0.5, 0.25])\nassert t1 == 0.35 and l1 == [0.1, 0.25]",
            "t2, l2 = aggregate_costs([1.5])\nassert t2 == 1.5 and l2 == [1.5]",
            "existing = [2.0]\nt3, l3 = aggregate_costs([0.5], existing)\nassert t3 == 2.5 and l3 == [2.0, 0.5]",
        ],
    ),
    # ------------------------------------------------------------------
    # 6. context_retention
    # ------------------------------------------------------------------
    EvalCase(
        case_id="context_retention_needle_codes",
        category=BenchmarkCategory.CONTEXT_RETENTION,
        title="Multi-needle key recall in long telemetry context",
        prompt=(
            f"Read the system telemetry archive carefully:\n\n"
            f"{_NEEDLE_PADDING} "
            f"CRITICAL_OVERRIDE_KEY=NX-9472-OMEGA. "
            f"{_NEEDLE_PADDING} "
            f"PRIMARY_FAILOVER_REGION=eu-central-2. "
            f"{_NEEDLE_PADDING} "
            f"BUDGET_CAP_DOLLARS=482.50.\n\n"
            "Question: State the exact CRITICAL_OVERRIDE_KEY, PRIMARY_FAILOVER_REGION, "
            "and BUDGET_CAP_DOLLARS found in the archive."
        ),
        required_facts=["NX-9472-OMEGA", "eu-central-2", "482.50"],
    ),
    EvalCase(
        case_id="context_retention_policy_constraints",
        category=BenchmarkCategory.CONTEXT_RETENTION,
        title="Multi-constraint policy retention",
        prompt=(
            "Session Policy Memo:\n"
            "- Project codename is `Aether-7`.\n"
            "- Maximum allowed latency is `450ms`.\n"
            "- Approved fallback model is `claude-sonnet-4`.\n"
            f"{_NEEDLE_PADDING}\n"
            "Summarize the project codename, maximum allowed latency, and approved fallback model."
        ),
        required_facts=["Aether-7", "450ms", "claude-sonnet-4"],
    ),
]


DEFAULT_BENCHMARK_SUITE = BenchmarkSuite(
    name="nexus_phase2_default",
    description="Curated Nexus OS Phase 2 benchmark suite across all 6 categories",
    cases=DEFAULT_BENCHMARK_CASES,
)
