"""Nexus OS — Intelligent Model Routing Engine (Step 2.5)."""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Literal, Protocol, runtime_checkable

import httpx
from pydantic import BaseModel, ConfigDict, Field

from packages.model_registry.health import HealthMonitor
from packages.model_registry.models import ModelConfig, normalize_capability
from packages.model_registry.registry import ModelRegistry
from packages.provider_adapters.base import (
    ModelProvider,
    ModelRequest,
    ModelResponse,
    ModelStreamChunk,
    ProviderError,
    ProviderUnavailableError,
)
from packages.provider_adapters.litellm_gateway import LiteLLMGatewayAdapter


class RoutingError(Exception):
    """Base error raised by ModelRouter."""


class NoAvailableModelError(RoutingError):
    """Raised when no registered model satisfies routing constraints and live health."""


class BudgetExceededError(RoutingError):
    """Raised when all eligible models violate cost or budget constraints."""


class TaskClassification(BaseModel):
    """Result of classifying an incoming prompt/request."""

    model_config = ConfigDict(populate_by_name=True)

    task_type: str = "general"
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    required_capabilities: list[str] = Field(default_factory=list)
    estimated_input_tokens: int = Field(default=500, ge=0)
    estimated_output_tokens: int = Field(default=500, ge=0)
    complexity: Literal["low", "medium", "high"] = "medium"


class BudgetCheckResult(BaseModel):
    """Structured result returned by a BudgetChecker callback."""

    model_config = ConfigDict(populate_by_name=True)

    allowed: bool = True
    reason: str = ""
    blocked_scope: str | None = None
    remaining_usd: float | None = None


@runtime_checkable
class BudgetChecker(Protocol):
    """Injected callback interface verifying budget before model selection/execution."""

    def __call__(
        self,
        estimated_cost_usd: float,
        context: dict[str, Any],
    ) -> BudgetCheckResult | bool | Awaitable[BudgetCheckResult | bool]: ...


class RoutingConstraints(BaseModel):
    """Filtering and preference inputs evaluated by ModelRouter."""

    model_config = ConfigDict(populate_by_name=True)

    required_capabilities: list[str] = Field(default_factory=list)
    min_context_window: int = Field(default=0, ge=0)
    max_cost_usd: float | None = Field(default=None, ge=0.0)
    max_latency_ms: float | None = Field(default=None, ge=0.0)
    preferred_model_id: str | None = None
    preferred_provider: str | None = None
    prefer_local: bool = False
    require_streaming: bool = False
    require_vision: bool = False
    require_structured_output: bool = False
    require_online: bool = False
    budget_context: dict[str, Any] = Field(default_factory=dict)


class RoutingDecision(BaseModel):
    """Outcome of intelligent model selection including ordered fallback chain."""

    model_config = ConfigDict(populate_by_name=True)

    selected_model: str
    fallback_chain: list[str] = Field(default_factory=list)
    task_type: str
    reason: str
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    budget_allowed: bool = True
    classification: TaskClassification | None = None
    candidate_scores: dict[str, float] = Field(default_factory=dict)


class TaskClassifier:
    """Fast heuristic task classifier mapping prompts & request flags to task types."""

    _CODING_KEYWORDS = (
        "code",
        "python",
        "typescript",
        "javascript",
        "rust",
        "sql",
        "function",
        "class ",
        "debug",
        "refactor",
        "bug",
        "stack trace",
        "traceback",
        "pytest",
        "fastapi",
        "api endpoint",
        "compile",
        "syntax",
        "algorithm",
    )
    _REASONING_KEYWORDS = (
        "reason",
        "prove",
        "proof",
        "analyze",
        "architecture",
        "trade-off",
        "tradeoff",
        "step by step",
        "step-by-step",
        "derive",
        "math",
        "theorem",
        "strategy",
        "evaluate",
        "root cause",
        "why does",
    )
    _VISION_KEYWORDS = ("image", "screenshot", "diagram", "picture", "photo", "ocr", "visual")
    _STRUCTURED_KEYWORDS = ("json", "schema", "pydantic", "structured output", "yaml", "csv")
    _TOOL_KEYWORDS = ("tool", "function call", "search the web", "run command", "execute")
    _SUMMARY_KEYWORDS = ("summarize", "summary", "tl;dr", "tldr", "condense", "brief")

    def classify(
        self,
        prompt: str,
        *,
        required_capabilities: list[str] | None = None,
        has_tools: bool = False,
        has_images: bool = False,
        structured_output: bool = False,
    ) -> TaskClassification:
        text = prompt.lower()
        est_input = max(64, len(prompt) // 4)
        est_output = min(2048, max(256, est_input // 2))

        explicit_caps = [normalize_capability(c) for c in (required_capabilities or []) if c]
        inferred_caps: list[str] = list(dict.fromkeys(explicit_caps))

        if has_images or "vision" in inferred_caps or any(kw in text for kw in self._VISION_KEYWORDS):
            if "vision" not in inferred_caps:
                inferred_caps.append("vision")
            if has_images or "vision" in explicit_caps:
                return TaskClassification(
                    task_type="vision",
                    confidence=0.92,
                    required_capabilities=inferred_caps,
                    estimated_input_tokens=est_input,
                    estimated_output_tokens=est_output,
                    complexity="medium",
                )

        if structured_output or "structured_output" in inferred_caps:
            if "structured_output" not in inferred_caps:
                inferred_caps.append("structured_output")
            return TaskClassification(
                task_type="structured_output",
                confidence=0.9,
                required_capabilities=inferred_caps,
                estimated_input_tokens=est_input,
                estimated_output_tokens=est_output,
                complexity="medium",
            )

        if has_tools or "tool_calling" in inferred_caps:
            if "tool_calling" not in inferred_caps:
                inferred_caps.append("tool_calling")
            return TaskClassification(
                task_type="tool_calling",
                confidence=0.9,
                required_capabilities=inferred_caps,
                estimated_input_tokens=est_input,
                estimated_output_tokens=est_output,
                complexity="medium",
            )

        coding_hits = sum(1 for kw in self._CODING_KEYWORDS if kw in text)
        reasoning_hits = sum(1 for kw in self._REASONING_KEYWORDS if kw in text)
        summary_hits = sum(1 for kw in self._SUMMARY_KEYWORDS if kw in text)

        if "coding" in inferred_caps or coding_hits > 0 and coding_hits >= reasoning_hits:
            if "coding" not in inferred_caps:
                inferred_caps.append("coding")
            complexity: Literal["low", "medium", "high"] = "high" if (len(prompt) > 800 or coding_hits >= 3) else "medium"
            return TaskClassification(
                task_type="coding",
                confidence=min(0.95, 0.7 + 0.08 * max(1, coding_hits)),
                required_capabilities=inferred_caps,
                estimated_input_tokens=est_input,
                estimated_output_tokens=max(512, est_output),
                complexity=complexity,
            )

        if "reasoning" in inferred_caps or reasoning_hits > 0:
            if "reasoning" not in inferred_caps:
                inferred_caps.append("reasoning")
            complexity = "high" if (len(prompt) > 600 or reasoning_hits >= 2) else "medium"
            return TaskClassification(
                task_type="reasoning",
                confidence=min(0.95, 0.7 + 0.08 * max(1, reasoning_hits)),
                required_capabilities=inferred_caps,
                estimated_input_tokens=est_input,
                estimated_output_tokens=max(768, est_output),
                complexity=complexity,
            )

        if any(kw in text for kw in self._STRUCTURED_KEYWORDS):
            if "structured_output" not in inferred_caps:
                inferred_caps.append("structured_output")
            return TaskClassification(
                task_type="structured_output",
                confidence=0.8,
                required_capabilities=inferred_caps,
                estimated_input_tokens=est_input,
                estimated_output_tokens=est_output,
                complexity="medium",
            )

        if any(kw in text for kw in self._TOOL_KEYWORDS):
            if "tool_calling" not in inferred_caps:
                inferred_caps.append("tool_calling")
            return TaskClassification(
                task_type="tool_calling",
                confidence=0.8,
                required_capabilities=inferred_caps,
                estimated_input_tokens=est_input,
                estimated_output_tokens=est_output,
                complexity="medium",
            )

        if summary_hits > 0:
            if "chat" not in inferred_caps:
                inferred_caps.append("chat")
            return TaskClassification(
                task_type="summarization",
                confidence=0.82,
                required_capabilities=inferred_caps,
                estimated_input_tokens=est_input,
                estimated_output_tokens=max(256, est_input // 4),
                complexity="low",
            )

        if "chat" not in inferred_caps:
            inferred_caps.append("chat")
        return TaskClassification(
            task_type="chat",
            confidence=0.75,
            required_capabilities=inferred_caps,
            estimated_input_tokens=est_input,
            estimated_output_tokens=est_output,
            complexity="low" if len(prompt) < 200 else "medium",
        )


def _extract_prompt_and_flags(request: ModelRequest) -> tuple[str, bool, bool, bool]:
    msgs = request.normalized_messages()
    parts: list[str] = []
    has_images = False
    for msg in msgs:
        content = msg.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for item in content:
                if isinstance(item, dict):
                    if item.get("type") in ("image", "image_url"):
                        has_images = True
                    elif isinstance(item.get("text"), str):
                        parts.append(item["text"])
    prompt_text = "\n".join(parts) if parts else (request.prompt or "general request")
    has_tools = bool(request.tools)
    structured = request.response_format is not None
    return prompt_text, has_tools, has_images, structured


class ModelRouter:
    """Intelligent router selecting optimal models & executing automatic fallbacks."""

    def __init__(
        self,
        *,
        registry: ModelRegistry,
        health_monitor: HealthMonitor | None = None,
        gateway: ModelProvider | None = None,
        budget_checker: BudgetChecker | Callable[..., Any] | None = None,
        classifier: TaskClassifier | None = None,
        fallback_groups: dict[str, list[str]] | None = None,
    ) -> None:
        self.registry = registry
        self.health_monitor = health_monitor or HealthMonitor()
        self.gateway: ModelProvider = gateway or LiteLLMGatewayAdapter()
        self.budget_checker = budget_checker
        self.classifier = classifier or TaskClassifier()
        self.fallback_groups = fallback_groups or {}

    @staticmethod
    def estimate_cost(model: ModelConfig, input_tokens: int, output_tokens: int) -> float:
        """Estimate request USD cost from model per-1k token rates."""
        in_cost = (max(0, input_tokens) / 1000.0) * model.cost_per_1k_input
        out_cost = (max(0, output_tokens) / 1000.0) * model.cost_per_1k_output
        return round(in_cost + out_cost, 6)

    async def _check_budget(self, estimated_cost_usd: float, context: dict[str, Any]) -> BudgetCheckResult:
        if self.budget_checker is None:
            return BudgetCheckResult(allowed=True)
        outcome = self.budget_checker(estimated_cost_usd, context)
        if inspect.isawaitable(outcome):
            outcome = await outcome
        if isinstance(outcome, BudgetCheckResult):
            return outcome
        if isinstance(outcome, bool):
            return BudgetCheckResult(
                allowed=outcome,
                reason="" if outcome else "Budget check denied request",
            )
        if isinstance(outcome, dict):
            return BudgetCheckResult(**outcome)
        return BudgetCheckResult(allowed=bool(getattr(outcome, "allowed", True)), reason=str(getattr(outcome, "reason", "")))

    def _model_satisfies_constraints(
        self,
        model: ModelConfig,
        constraints: RoutingConstraints,
        effective_capabilities: list[str],
    ) -> bool:
        if not model.enabled:
            return False
        if model.context_window < constraints.min_context_window:
            return False
        if constraints.require_streaming and not model.supports_streaming:
            return False
        if constraints.require_vision and not model.supports_vision:
            return False
        if constraints.require_structured_output and not model.supports_structured_output:
            return False
        for cap in effective_capabilities:
            if not model.has_capability(cap):
                return False
        if not self.health_monitor.is_available(
            model.model_id, allow_unknown=not constraints.require_online
        ):
            return False

        if constraints.max_latency_ms is not None:
            state = self.health_monitor.get_state(model.model_id)
            observed_latency = state.latency_ms if state.latency_ms is not None else model.avg_latency_ms
            if observed_latency is not None and observed_latency > constraints.max_latency_ms:
                return False
        return True

    def _score_candidate(
        self,
        model: ModelConfig,
        classification: TaskClassification,
        constraints: RoutingConstraints,
        estimated_cost_usd: float,
    ) -> float:
        score = 0.0
        state = self.health_monitor.get_state(model.model_id)

        # 1. Live health preference
        if state.status == "online":
            score += 30.0
        elif state.status == "degraded":
            score += 10.0

        # 2. User preferences
        if constraints.preferred_model_id and model.model_id == constraints.preferred_model_id:
            score += 50.0
        if constraints.preferred_provider and model.provider == constraints.preferred_provider:
            score += 15.0
        if constraints.prefer_local and model.is_local:
            score += 20.0

        # 3. Task capability & benchmark alignment
        task_cap = classification.task_type
        if task_cap in ("coding", "reasoning", "vision", "tool_calling", "structured_output") and model.has_capability(task_cap):
            score += 20.0
        if classification.complexity == "high" and model.has_capability("reasoning"):
            score += 8.0

        bench_score = model.benchmark_scores.get(task_cap)
        if bench_score is None and model.benchmark_scores:
            bench_score = sum(model.benchmark_scores.values()) / len(model.benchmark_scores)
        score += (bench_score if bench_score is not None else 0.75) * 20.0

        # 4. Reliability (penalized by recent errors)
        reliability = max(0.0, model.reliability_score - (state.consecutive_failures * 0.15))
        score += reliability * 15.0

        # 5. Latency efficiency
        latency_ms = state.latency_ms if state.latency_ms is not None else model.avg_latency_ms
        if latency_ms is not None:
            score += max(0.0, 10.0 - min(latency_ms, 5000.0) / 500.0)
        else:
            score += 5.0

        # 6. Cost efficiency (cheaper models gain advantage, especially on low/medium complexity)
        cost_weight = 18.0 if classification.complexity == "low" else 10.0
        cost_factor = 1.0 / (1.0 + estimated_cost_usd * 100.0)
        score += cost_factor * cost_weight

        return round(score, 3)

    async def route(
        self,
        prompt: str,
        constraints: RoutingConstraints | None = None,
        **kwargs: Any,
    ) -> RoutingDecision:
        """Select the best available model and ordered fallback chain for a prompt."""
        resolved = constraints or RoutingConstraints(**kwargs)
        classification = self.classifier.classify(
            prompt,
            required_capabilities=resolved.required_capabilities,
            has_images=resolved.require_vision,
            structured_output=resolved.require_structured_output,
        )

        # Enforce explicit capabilities + task-specific capabilities when not purely general chat
        explicit_caps = [normalize_capability(c) for c in resolved.required_capabilities if c]
        if resolved.require_vision and "vision" not in explicit_caps:
            explicit_caps.append("vision")
        if resolved.require_structured_output and "structured_output" not in explicit_caps:
            explicit_caps.append("structured_output")
        if (
            classification.task_type in ("coding", "reasoning", "tool_calling", "vision", "structured_output")
            and classification.task_type not in explicit_caps
        ):
            explicit_caps.append(classification.task_type)

        all_models = self.registry.list_all(enabled_only=True)
        capable_models = [
            m for m in all_models if self._model_satisfies_constraints(m, resolved, explicit_caps)
        ]

        # Graceful relaxation: if task-inferred capability excluded everything (e.g. small local registry),
        # retry with only caller's explicit constraints before failing.
        if not capable_models and resolved.required_capabilities != explicit_caps:
            strict_explicit = [normalize_capability(c) for c in resolved.required_capabilities if c]
            if resolved.require_vision and "vision" not in strict_explicit:
                strict_explicit.append("vision")
            if resolved.require_structured_output and "structured_output" not in strict_explicit:
                strict_explicit.append("structured_output")
            capable_models = [
                m for m in all_models if self._model_satisfies_constraints(m, resolved, strict_explicit)
            ]

        if not capable_models:
            raise NoAvailableModelError(
                f"No enabled healthy model matches requirements (task={classification.task_type}, "
                f"caps={explicit_caps}, min_context={resolved.min_context_window})"
            )

        # Cost filtering & scoring
        cost_filtered: list[tuple[ModelConfig, float, float]] = []
        for model in capable_models:
            est_cost = self.estimate_cost(
                model,
                classification.estimated_input_tokens,
                classification.estimated_output_tokens,
            )
            if resolved.max_cost_usd is not None and est_cost > resolved.max_cost_usd:
                continue
            score = self._score_candidate(model, classification, resolved, est_cost)
            cost_filtered.append((model, est_cost, score))

        if not cost_filtered:
            raise BudgetExceededError(
                f"All capable models exceed max_cost_usd={resolved.max_cost_usd}"
            )

        cost_filtered.sort(key=lambda item: item[2], reverse=True)

        budget_approved: list[tuple[ModelConfig, float, float]] = []
        last_budget_reason = "Budget check failed"
        budget_ctx = {
            **resolved.budget_context,
            "task_type": classification.task_type,
        }
        for model, est_cost, score in cost_filtered:
            check = await self._check_budget(est_cost, {**budget_ctx, "model_id": model.model_id})
            if check.allowed:
                budget_approved.append((model, est_cost, score))
            else:
                last_budget_reason = check.reason or f"Budget denied for {model.model_id}"

        if not budget_approved:
            raise BudgetExceededError(last_budget_reason)

        selected_cfg, selected_cost, _ = budget_approved[0]
        fallback_chain = [cfg.model_id for cfg, _, _ in budget_approved[1:]]
        for configured_fb in self.fallback_groups.get(selected_cfg.model_id, []):
            if (
                configured_fb != selected_cfg.model_id
                and configured_fb not in fallback_chain
                and self.registry.get(configured_fb) is not None
                and self.health_monitor.is_available(configured_fb, allow_unknown=not resolved.require_online)
            ):
                fallback_chain.append(configured_fb)

        candidate_scores = {cfg.model_id: score for cfg, _, score in budget_approved}
        reason_parts = [
            f"task={classification.task_type}",
            f"health={self.health_monitor.get_state(selected_cfg.model_id).status}",
            f"est_cost=${selected_cost:.6f}",
        ]
        if resolved.preferred_model_id == selected_cfg.model_id:
            reason_parts.append("preferred_model_matched")
        if selected_cfg.is_local:
            reason_parts.append("local_model")

        return RoutingDecision(
            selected_model=selected_cfg.model_id,
            fallback_chain=fallback_chain,
            task_type=classification.task_type,
            reason=", ".join(reason_parts),
            estimated_cost_usd=selected_cost,
            budget_allowed=True,
            classification=classification,
            candidate_scores=candidate_scores,
        )

    def _build_constraints_from_request(
        self,
        request: ModelRequest,
        constraints: RoutingConstraints | None,
        kwargs: dict[str, Any],
    ) -> tuple[str, RoutingConstraints]:
        prompt_text, has_tools, has_images, structured = _extract_prompt_and_flags(request)
        if constraints is not None:
            resolved = constraints
        else:
            req_caps = list(kwargs.pop("required_capabilities", []) or [])
            if has_tools and "tool_calling" not in req_caps:
                req_caps.append("tool_calling")
            preferred = kwargs.pop("preferred_model_id", None)
            if preferred is None and request.model and request.model != "auto":
                preferred = request.model
            resolved = RoutingConstraints(
                required_capabilities=req_caps,
                preferred_model_id=preferred,
                require_streaming=request.stream or bool(kwargs.pop("require_streaming", False)),
                require_vision=has_images or bool(kwargs.pop("require_vision", False)),
                require_structured_output=structured or bool(kwargs.pop("require_structured_output", False)),
                **kwargs,
            )
        return prompt_text, resolved

    def _prepare_gateway_request(self, request: ModelRequest, model_id: str) -> ModelRequest:
        cfg = self.registry.get(model_id)
        meta = dict(request.metadata)
        if cfg is not None:
            meta["litellm_model"] = cfg.litellm_model
            meta["provider"] = cfg.provider
        return request.model_copy(update={"model": model_id, "metadata": meta})

    async def route_and_generate(
        self,
        request: ModelRequest,
        constraints: RoutingConstraints | None = None,
        **kwargs: Any,
    ) -> ModelResponse:
        """Route request to best model and execute with automatic fallback on failure."""
        prompt_text, resolved = self._build_constraints_from_request(request, constraints, dict(kwargs))
        decision = await self.route(prompt_text, resolved)

        candidates = [decision.selected_model, *decision.fallback_chain]
        attempted: list[str] = []
        errors: list[str] = []

        for idx, candidate_id in enumerate(candidates):
            attempted.append(candidate_id)
            candidate_req = self._prepare_gateway_request(request, candidate_id)
            try:
                response = await self.gateway.generate(candidate_req)
                self.health_monitor.record_success(candidate_id, latency_ms=response.latency_ms)
                raw = dict(response.raw)
                raw["routing_decision"] = decision.model_dump()
                return response.model_copy(
                    update={
                        "model": response.model or candidate_id,
                        "fallback_used": response.fallback_used or (idx > 0),
                        "attempted_models": attempted,
                        "raw": raw,
                    }
                )
            except (ProviderError, httpx.HTTPError, TimeoutError) as exc:
                errors.append(f"{candidate_id}: {exc}")
                self.health_monitor.record_failure(candidate_id, error=str(exc))

        raise ProviderUnavailableError(
            f"All routed model candidates failed ({'; '.join(errors)})",
            provider="router",
        )

    async def route_and_stream(
        self,
        request: ModelRequest,
        constraints: RoutingConstraints | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ModelStreamChunk]:
        """Route request to best model and stream chunks with automatic fallback before output."""
        prompt_text, resolved = self._build_constraints_from_request(request, constraints, dict(kwargs))
        decision = await self.route(prompt_text, resolved)

        candidates = [decision.selected_model, *decision.fallback_chain]
        errors: list[str] = []

        for idx, candidate_id in enumerate(candidates):
            candidate_req = self._prepare_gateway_request(request, candidate_id)
            yielded_any = False
            try:
                async for chunk in self.gateway.stream(candidate_req):
                    yielded_any = True
                    raw = dict(chunk.raw)
                    raw.setdefault("routing_decision", decision.model_dump())
                    raw.setdefault("fallback_used", idx > 0)
                    yield chunk.model_copy(update={"raw": raw})
                self.health_monitor.record_success(candidate_id, latency_ms=0.0)
                return
            except (ProviderError, httpx.HTTPError, TimeoutError) as exc:
                errors.append(f"{candidate_id}: {exc}")
                self.health_monitor.record_failure(candidate_id, error=str(exc))
                if yielded_any:
                    raise ProviderUnavailableError(
                        f"Stream failed mid-response on {candidate_id}: {exc}",
                        provider="router",
                    ) from exc

        raise ProviderUnavailableError(
            f"All routed streaming candidates failed ({'; '.join(errors)})",
            provider="router",
        )

    async def generate(self, request: ModelRequest) -> ModelResponse:
        """ModelProvider-compatible entrypoint delegating to route_and_generate."""
        return await self.route_and_generate(request)

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamChunk]:
        """ModelProvider-compatible entrypoint delegating to route_and_stream."""
        async for chunk in self.route_and_stream(request):
            yield chunk
