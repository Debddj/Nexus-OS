"""Tests for Nexus OS Phase 2 Model Gateway, Registry, Discovery, Health, and Routing."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from packages.contracts import (
    GatewayUsage,
    ModelCapability,
    ModelHealthStatus,
    ModelRoutingSummary,
    TaskCategory,
)
from packages.model_registry import (
    BudgetCheckResult,
    BudgetExceededError,
    HealthMonitor,
    ModelConfig,
    ModelDiscoveryService,
    ModelEntry,
    ModelRegistry,
    ModelRouter,
    NoAvailableModelError,
    RoutingConstraints,
    TaskClassifier,
)
from packages.provider_adapters import (
    AnthropicAdapter,
    LiteLLMGatewayAdapter,
    ModelProvider,
    ModelRequest,
    ModelResponse,
    ModelStreamChunk,
    OllamaAdapter,
    OpenAIAdapter,
    ProviderCapabilities,
    ProviderHealth,
    ProviderUnavailableError,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
LITELLM_CONFIG_PATH = ROOT_DIR / "infrastructure" / "litellm" / "config.yaml"


def _build_sample_registry() -> ModelRegistry:
    registry = ModelRegistry()
    registry.register_many(
        [
            ModelConfig(
                model_id="gpt-4o",
                provider="openai",
                model_name="gpt-4o",
                litellm_model="openai/gpt-4o",
                capabilities=["chat", "coding", "vision", "tool_calling", "structured_output"],
                context_window=128000,
                supports_streaming=True,
                supports_vision=True,
                supports_structured_output=True,
                cost_per_1k_input=0.0025,
                cost_per_1k_output=0.01,
                benchmark_scores={"coding": 0.9, "reasoning": 0.86},
            ),
            ModelConfig(
                model_id="claude-sonnet-4",
                provider="anthropic",
                model_name="claude-sonnet-4-20250514",
                litellm_model="anthropic/claude-sonnet-4-20250514",
                capabilities=["chat", "coding", "reasoning", "vision", "tool_calling", "structured_output"],
                context_window=200000,
                supports_streaming=True,
                supports_vision=True,
                supports_structured_output=True,
                cost_per_1k_input=0.003,
                cost_per_1k_output=0.015,
                benchmark_scores={"coding": 0.94, "reasoning": 0.92},
            ),
            ModelConfig(
                model_id="o3",
                provider="openai",
                model_name="o3",
                litellm_model="openai/o3",
                capabilities=["chat", "coding", "reasoning", "tool_calling", "structured_output"],
                context_window=200000,
                supports_streaming=True,
                supports_structured_output=True,
                cost_per_1k_input=0.01,
                cost_per_1k_output=0.04,
                benchmark_scores={"reasoning": 0.97, "coding": 0.92},
            ),
            ModelConfig(
                model_id="llama3.2",
                provider="ollama",
                model_name="llama3.2",
                litellm_model="ollama/llama3.2",
                capabilities=["chat", "coding", "tool_calling"],
                context_window=32768,
                supports_streaming=True,
                supports_structured_output=True,
                is_local=True,
                cost_per_1k_input=0.0,
                cost_per_1k_output=0.0,
                benchmark_scores={"coding": 0.72, "chat": 0.8},
            ),
        ]
    )
    return registry


def test_contracts_and_registry_validation() -> None:
    assert ModelHealthStatus.UNKNOWN.value == "unknown"
    assert ModelCapability.STRUCTURED_OUTPUT.value == "structured_output"
    assert TaskCategory.CODING.value == "coding"
    usage = GatewayUsage(prompt_tokens=10, completion_tokens=20, total_tokens=30, cost_usd=0.001)
    assert usage.total_tokens == 30
    summary = ModelRoutingSummary(selected_model="gpt-4o", fallback_chain=["llama3.2"], task_type="coding")
    assert summary.budget_allowed is True

    cfg = ModelConfig(
        model_id="custom-coder",
        provider="openai",
        model_name="gpt-4o",
        capabilities=["code", "tools", "vision", "structured_outputs"],
    )
    assert cfg.has_capability("coding")
    assert cfg.has_capability("tool_calling")
    assert cfg.supports_vision is True
    assert cfg.supports_structured_output is True
    assert cfg.litellm_model == "openai/gpt-4o"

    registry = ModelRegistry()
    registry.register(
        ModelEntry(
            id="legacy-entry",
            provider="ollama",
            litellm_model="ollama/llama3.2",
            context_window=16384,
        )
    )
    loaded = registry.get("legacy-entry")
    assert loaded is not None
    assert loaded.is_local is True
    assert loaded.context_window == 16384

    registry.register(cfg)
    assert len(registry.find_by_capability("coding", min_context_window=100000)) == 1
    updated = registry.update_benchmark_score("custom-coder", "coding", 0.91)
    assert updated is not None
    assert updated.benchmark_scores["coding"] == pytest.approx(0.91)


def test_litellm_config_yaml_has_router_settings() -> None:
    raw = yaml.safe_load(LITELLM_CONFIG_PATH.read_text(encoding="utf-8"))
    assert len(raw["model_list"]) >= 12
    router = raw["router_settings"]
    assert router["routing_strategy"] == "latency-based-routing"
    assert router["num_retries"] >= 1
    assert router["cooldown_time"] >= 1
    assert isinstance(router["fallbacks"], list) and len(router["fallbacks"]) >= 5


@pytest.mark.asyncio
async def test_discovery_from_yaml_litellm_and_ollama() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/model/info":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "model_name": "gpt-4o",
                            "litellm_params": {"model": "openai/gpt-4o"},
                            "model_info": {"max_input_tokens": 128000, "supports_vision": True},
                        }
                    ]
                },
            )
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": "llama3.2:latest"},
                        {"name": "mistral:7b"},
                    ]
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        service = ModelDiscoveryService(
            config_path=LITELLM_CONFIG_PATH,
            litellm_base_url="http://litellm.test",
            ollama_base_url="http://ollama.test",
            http_client=client,
        )
        registry = ModelRegistry()
        discovered = await service.discover_all(registry)

    by_id = {m.model_id: m for m in discovered}
    assert "gpt-4o" in by_id
    assert by_id["gpt-4o"].metadata_verified is True
    assert by_id["claude-sonnet-4"].metadata_verified is False
    assert "mistral:7b" in by_id
    assert by_id["mistral:7b"].is_local is True
    assert by_id["mistral:7b"].cost_per_1k_input == 0.0
    assert registry.get("mistral:7b") is not None


@pytest.mark.asyncio
async def test_health_monitor_never_fakes_online_and_checks_real_endpoints() -> None:
    # 1. Unconfigured OpenAI/Anthropic and unreachable Ollama
    def unreachable_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(unreachable_handler)) as offline_client:
        monitor = HealthMonitor(
            adapters={
                "openai": OpenAIAdapter(api_key="", http_client=offline_client),
                "anthropic": AnthropicAdapter(api_key="", http_client=offline_client),
                "ollama": OllamaAdapter(base_url="http://ollama.test", http_client=offline_client),
            },
            failure_threshold=1,
            cooldown_seconds=30.0,
        )

        # Initial status before probing MUST be "unknown"
        assert monitor.get_state("gpt-4o").status == "unknown"

        registry = _build_sample_registry()
        states = await monitor.check_all(registry.list_all())
        assert states["gpt-4o"].status == "unconfigured"
        assert states["claude-sonnet-4"].status == "unconfigured"
        assert states["llama3.2"].status == "offline"
        assert monitor.is_available("gpt-4o") is False
        assert monitor.is_available("llama3.2") is False

    # 2. Online OpenAI + partial Ollama (llama3.2 pulled, qwen2.5-coder missing) + rate-limited Anthropic
    def mixed_handler(request: httpx.Request) -> httpx.Response:
        if "openai.test" in str(request.url) and request.url.path == "/v1/models":
            return httpx.Response(
                200,
                headers={"x-ratelimit-remaining-requests": "95"},
                json={"data": [{"id": "gpt-4o"}, {"id": "o3"}]},
            )
        if "anthropic.test" in str(request.url) and request.url.path == "/v1/models":
            return httpx.Response(429, json={"error": "rate_limit"})
        if "ollama.test" in str(request.url) and request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "llama3.2:latest"}]})
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(mixed_handler)) as client:
        openai_adapter = OpenAIAdapter(api_key="sk-test-valid", base_url="http://openai.test", http_client=client)
        anthropic_adapter = AnthropicAdapter(
            api_key="sk-ant-valid", base_url="http://anthropic.test", http_client=client
        )
        ollama_adapter = OllamaAdapter(base_url="http://ollama.test", http_client=client)

        caps = await ollama_adapter.get_capabilities()
        assert caps.verified is True
        assert "llama3.2:latest" in caps.models

        monitor = HealthMonitor(
            adapters={"openai": openai_adapter, "anthropic": anthropic_adapter, "ollama": ollama_adapter}
        )
        models = [
            ModelConfig(model_id="gpt-4o", provider="openai", model_name="gpt-4o"),
            ModelConfig(model_id="claude-sonnet-4", provider="anthropic", model_name="claude-sonnet-4-20250514"),
            ModelConfig(model_id="llama3.2", provider="ollama", model_name="llama3.2"),
            ModelConfig(model_id="qwen2.5-coder", provider="ollama", model_name="qwen2.5-coder"),
        ]
        results = await monitor.check_all(models)
        assert results["gpt-4o"].status == "online"
        assert results["gpt-4o"].rate_limit_remaining == 95
        assert results["gpt-4o"].latency_ms is not None
        assert results["claude-sonnet-4"].status == "degraded"
        assert results["claude-sonnet-4"].error_count == 1
        assert results["llama3.2"].status == "online"
        assert results["qwen2.5-coder"].status == "offline"
        assert "not pulled" in (results["qwen2.5-coder"].last_error or "")


@pytest.mark.asyncio
async def test_litellm_gateway_proxy_http_and_sdk_fallback() -> None:
    # 1. Proxy HTTP completion and SSE streaming
    def proxy_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content.decode("utf-8"))
        if body.get("stream"):
            sse = (
                'data: {"choices":[{"delta":{"content":"Hello "},"finish_reason":null}]}\n\n'
                'data: {"choices":[{"delta":{"content":"Nexus"},"finish_reason":"stop"}],"usage":{"prompt_tokens":5,"completion_tokens":2,"total_tokens":7}}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "ok-from-proxy"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(proxy_handler)) as client:
        gw = LiteLLMGatewayAdapter(
            base_url="http://litellm.local:4000",
            api_key="sk-master",
            use_proxy=True,
            http_client=client,
        )
        res = await gw.generate(ModelRequest(model="gpt-4o", prompt="Say hi"))
        assert res.content == "ok-from-proxy"
        assert res.total_tokens == 20
        assert res.fallback_used is False

        chunks = [c async for c in gw.stream(ModelRequest(model="gpt-4o", prompt="Stream", stream=True))]
        assert "".join(c.delta for c in chunks) == "Hello Nexus"
        assert chunks[-1].is_final is True

    # 2. SDK mode retries + fallback group + cooldown
    calls: list[str] = []

    async def fake_acompletion(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs["model"])
        if kwargs["model"] == "openai/gpt-4o":
            raise RuntimeError("primary provider 503")
        return {
            "choices": [{"message": {"content": "recovered via claude"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        }

    sdk_gw = LiteLLMGatewayAdapter(
        use_proxy=False,
        acompletion_fn=fake_acompletion,
        num_retries=1,
        retry_backoff_seconds=0.0,
        cooldown_seconds=120.0,
        fallback_groups={"gpt-4o": ["claude-sonnet-4"]},
        model_aliases={
            "gpt-4o": "openai/gpt-4o",
            "claude-sonnet-4": "anthropic/claude-sonnet-4-20250514",
        },
    )
    fb_res = await sdk_gw.generate(ModelRequest(model="gpt-4o", prompt="Help"))
    assert fb_res.content == "recovered via claude"
    assert fb_res.model == "claude-sonnet-4"
    assert fb_res.fallback_used is True
    assert fb_res.attempted_models == ["gpt-4o", "claude-sonnet-4"]
    assert sdk_gw.is_in_cooldown("gpt-4o") is True
    assert calls == ["openai/gpt-4o", "openai/gpt-4o", "anthropic/claude-sonnet-4-20250514"]


@pytest.mark.asyncio
async def test_model_router_intelligent_selection_cost_and_budget() -> None:
    registry = _build_sample_registry()
    monitor = HealthMonitor()
    for mid in ("gpt-4o", "claude-sonnet-4", "o3", "llama3.2"):
        monitor.record_success(mid, latency_ms=120.0)

    classifier = TaskClassifier()
    assert classifier.classify("Write a Python FastAPI endpoint and debug the SQL query").task_type == "coding"
    assert classifier.classify("Prove this theorem step by step and evaluate tradeoffs").task_type == "reasoning"

    # 1. Reasoning with high context prefers o3 or claude-sonnet-4 (excludes llama3.2 with 32k context)
    router = ModelRouter(registry=registry, health_monitor=monitor)
    decision = await router.route(
        "Analyze the distributed consensus architecture and prove liveness step by step",
        RoutingConstraints(required_capabilities=["reasoning"], min_context_window=150000),
    )
    assert decision.selected_model in ("o3", "claude-sonnet-4")
    assert "llama3.2" not in decision.fallback_chain
    assert decision.task_type == "reasoning"

    # 2. Strict max_cost_usd=0.0 selects free local llama3.2
    free_decision = await router.route(
        "Write a small python helper function",
        RoutingConstraints(max_cost_usd=0.0),
    )
    assert free_decision.selected_model == "llama3.2"
    assert free_decision.estimated_cost_usd == 0.0

    # 3. BudgetChecker automatically downgrades away from paid models when remaining budget is tiny
    async def tight_budget_checker(est_cost: float, _ctx: dict[str, Any]) -> BudgetCheckResult:
        if est_cost > 0.0:
            return BudgetCheckResult(allowed=False, reason="Daily paid budget exhausted", blocked_scope="global")
        return BudgetCheckResult(allowed=True)

    budget_router = ModelRouter(registry=registry, health_monitor=monitor, budget_checker=tight_budget_checker)
    downgraded = await budget_router.route("Refactor this Python function")
    assert downgraded.selected_model == "llama3.2"

    # 4. BudgetChecker blocking everything raises BudgetExceededError
    always_deny_router = ModelRouter(
        registry=registry,
        health_monitor=monitor,
        budget_checker=lambda _cost, _ctx: False,
    )
    with pytest.raises(BudgetExceededError):
        await always_deny_router.route("Hello")

    # 5. Offline/unconfigured models are excluded; if none match, raise NoAvailableModelError
    monitor.record_failure("o3", error="down", status="offline")
    monitor.record_failure("claude-sonnet-4", error="missing key", status="unconfigured")
    monitor.record_failure("gpt-4o", error="down", status="offline")
    monitor.record_failure("llama3.2", error="down", status="offline")
    with pytest.raises(NoAvailableModelError):
        await router.route("Any prompt")


class _FailingPrimaryGateway(ModelProvider):
    provider_name = "stub"

    def __init__(self, fail_models: set[str]) -> None:
        self.fail_models = fail_models
        self.calls: list[str] = []

    async def generate(self, request: ModelRequest) -> ModelResponse:
        self.calls.append(request.model)
        if request.model in self.fail_models:
            raise ProviderUnavailableError(f"{request.model} timed out", provider="stub")
        return ModelResponse(
            model=request.model,
            provider="stub",
            content=f"handled by {request.model}",
            prompt_tokens=10,
            completion_tokens=6,
            total_tokens=16,
            latency_ms=42.0,
        )

    async def stream(self, request: ModelRequest):
        self.calls.append(request.model)
        if request.model in self.fail_models:
            raise ProviderUnavailableError(f"{request.model} stream failed", provider="stub")
        yield ModelStreamChunk(model=request.model, delta="chunk-1 ", is_final=False)
        yield ModelStreamChunk(model=request.model, delta="chunk-2", finish_reason="stop", is_final=True)

    async def health_check(self) -> ProviderHealth:
        return ProviderHealth(provider="stub", status="online")

    async def get_capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(provider="stub", verified=True)


@pytest.mark.asyncio
async def test_model_router_automatic_fallback_on_generate_and_stream() -> None:
    registry = _build_sample_registry()
    monitor = HealthMonitor()
    for mid in ("gpt-4o", "claude-sonnet-4", "o3", "llama3.2"):
        monitor.record_success(mid, latency_ms=50.0)

    gateway = _FailingPrimaryGateway(fail_models={"claude-sonnet-4"})
    router = ModelRouter(registry=registry, health_monitor=monitor, gateway=gateway)

    # Prefer claude-sonnet-4, which fails -> router automatically falls back!
    response = await router.route_and_generate(
        ModelRequest(model="claude-sonnet-4", prompt="Write a clean python dataclass"),
    )
    assert response.fallback_used is True
    assert response.attempted_models[0] == "claude-sonnet-4"
    assert len(response.attempted_models) == 2
    assert response.model != "claude-sonnet-4"
    assert "handled by" in response.content
    assert monitor.get_state("claude-sonnet-4").error_count == 1
    assert monitor.is_in_cooldown("claude-sonnet-4") is True

    # Next stream request prefers gpt-4o (or auto) when gpt-4o fails -> falls back to next healthy model
    gateway.fail_models.add("gpt-4o")
    chunks = [
        c
        async for c in router.route_and_stream(
            ModelRequest(model="gpt-4o", prompt="Stream a Python summary", stream=True),
        )
    ]
    assert "".join(c.delta for c in chunks) == "chunk-1 chunk-2"
    assert chunks[-1].model not in ("claude-sonnet-4", "gpt-4o")


@pytest.mark.asyncio
async def test_litellm_gateway_connect_error_skips_retries_and_sleep() -> None:
    attempts = 0

    def connect_fail_handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ConnectError("connection refused", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(connect_fail_handler)) as client:
        gw = LiteLLMGatewayAdapter(
            base_url="http://litellm.closed:4000",
            use_proxy=True,
            num_retries=3,
            retry_backoff_seconds=5.0,
            fallback_groups={},
            http_client=client,
        )
        with pytest.raises(ProviderUnavailableError):
            await gw.generate(ModelRequest(model="gpt-4o", prompt="hi"))

    assert attempts == 1
    assert gw._proxy_timeout().connect == 2.0

