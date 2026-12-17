"""Nexus OS — Provider-Specific Adapters for OpenAI, Anthropic, and Ollama (Step 2.3)."""

from __future__ import annotations

import os
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from packages.provider_adapters.base import (
    ModelProvider,
    ModelRequest,
    ModelResponse,
    ModelStreamChunk,
    ProviderCapabilities,
    ProviderHealth,
)
from packages.provider_adapters.litellm_gateway import LiteLLMGatewayAdapter

PROVIDER_MODEL_CATALOG: dict[str, dict[str, dict[str, Any]]] = {
    "openai": {
        "gpt-4o": {
            "model_name": "gpt-4o",
            "litellm_model": "openai/gpt-4o",
            "context_window": 128000,
            "capabilities": ["chat", "coding", "vision", "tool_calling", "structured_output"],
            "supports_streaming": True,
            "supports_vision": True,
            "supports_structured_output": True,
            "is_local": False,
            "cost_per_1k_input": 0.0025,
            "cost_per_1k_output": 0.01,
        },
        "gpt-4o-mini": {
            "model_name": "gpt-4o-mini",
            "litellm_model": "openai/gpt-4o-mini",
            "context_window": 128000,
            "capabilities": ["chat", "coding", "tool_calling", "structured_output"],
            "supports_streaming": True,
            "supports_vision": False,
            "supports_structured_output": True,
            "is_local": False,
            "cost_per_1k_input": 0.00015,
            "cost_per_1k_output": 0.0006,
        },
        "o3": {
            "model_name": "o3",
            "litellm_model": "openai/o3",
            "context_window": 200000,
            "capabilities": ["chat", "coding", "reasoning", "tool_calling", "structured_output"],
            "supports_streaming": True,
            "supports_vision": True,
            "supports_structured_output": True,
            "is_local": False,
            "cost_per_1k_input": 0.01,
            "cost_per_1k_output": 0.04,
        },
        "o3-mini": {
            "model_name": "o3-mini",
            "litellm_model": "openai/o3-mini",
            "context_window": 200000,
            "capabilities": ["chat", "coding", "reasoning", "tool_calling", "structured_output"],
            "supports_streaming": True,
            "supports_vision": False,
            "supports_structured_output": True,
            "is_local": False,
            "cost_per_1k_input": 0.0011,
            "cost_per_1k_output": 0.0044,
        },
        "codex": {
            "model_name": "codex-mini-latest",
            "litellm_model": "openai/codex-mini-latest",
            "context_window": 200000,
            "capabilities": ["chat", "coding", "reasoning", "tool_calling"],
            "supports_streaming": True,
            "supports_vision": False,
            "supports_structured_output": True,
            "is_local": False,
            "cost_per_1k_input": 0.0015,
            "cost_per_1k_output": 0.006,
        },
    },
    "anthropic": {
        "claude-opus-4": {
            "model_name": "claude-opus-4-20250514",
            "litellm_model": "anthropic/claude-opus-4-20250514",
            "context_window": 200000,
            "capabilities": ["chat", "coding", "reasoning", "vision", "tool_calling", "structured_output"],
            "supports_streaming": True,
            "supports_vision": True,
            "supports_structured_output": True,
            "is_local": False,
            "cost_per_1k_input": 0.015,
            "cost_per_1k_output": 0.075,
        },
        "claude-sonnet-4": {
            "model_name": "claude-sonnet-4-20250514",
            "litellm_model": "anthropic/claude-sonnet-4-20250514",
            "context_window": 200000,
            "capabilities": ["chat", "coding", "reasoning", "vision", "tool_calling", "structured_output"],
            "supports_streaming": True,
            "supports_vision": True,
            "supports_structured_output": True,
            "is_local": False,
            "cost_per_1k_input": 0.003,
            "cost_per_1k_output": 0.015,
        },
        "claude-haiku-3.5": {
            "model_name": "claude-3-5-haiku-20241022",
            "litellm_model": "anthropic/claude-3-5-haiku-20241022",
            "context_window": 200000,
            "capabilities": ["chat", "coding", "tool_calling", "structured_output"],
            "supports_streaming": True,
            "supports_vision": False,
            "supports_structured_output": True,
            "is_local": False,
            "cost_per_1k_input": 0.0008,
            "cost_per_1k_output": 0.004,
        },
    },
    "ollama": {
        "llama3.2": {
            "model_name": "llama3.2",
            "litellm_model": "ollama/llama3.2",
            "context_window": 128000,
            "capabilities": ["chat", "coding", "tool_calling"],
            "supports_streaming": True,
            "supports_vision": False,
            "supports_structured_output": True,
            "is_local": True,
            "cost_per_1k_input": 0.0,
            "cost_per_1k_output": 0.0,
        },
        "qwen2.5-coder": {
            "model_name": "qwen2.5-coder",
            "litellm_model": "ollama/qwen2.5-coder",
            "context_window": 32768,
            "capabilities": ["chat", "coding", "structured_output"],
            "supports_streaming": True,
            "supports_vision": False,
            "supports_structured_output": True,
            "is_local": True,
            "cost_per_1k_input": 0.0,
            "cost_per_1k_output": 0.0,
        },
        "deepseek-r1": {
            "model_name": "deepseek-r1:8b",
            "litellm_model": "ollama/deepseek-r1:8b",
            "context_window": 65536,
            "capabilities": ["chat", "coding", "reasoning"],
            "supports_streaming": True,
            "supports_vision": False,
            "supports_structured_output": False,
            "is_local": True,
            "cost_per_1k_input": 0.0,
            "cost_per_1k_output": 0.0,
        },
        "hermes3": {
            "model_name": "hermes3",
            "litellm_model": "ollama/hermes3",
            "context_window": 128000,
            "capabilities": ["chat", "tool_calling", "structured_output"],
            "supports_streaming": True,
            "supports_vision": False,
            "supports_structured_output": True,
            "is_local": True,
            "cost_per_1k_input": 0.0,
            "cost_per_1k_output": 0.0,
        },
    },
}


class _BaseGatewayBackedAdapter(ModelProvider):
    """Shared base for provider adapters delegating execution to LiteLLMGatewayAdapter."""

    provider_name = "base"
    is_local = False

    def __init__(
        self,
        *,
        gateway: LiteLLMGatewayAdapter | None = None,
        http_client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 5.0,
    ) -> None:
        self._gateway = gateway
        self._http_client = http_client
        self.timeout_seconds = timeout_seconds

    def _get_gateway(self) -> LiteLLMGatewayAdapter:
        if self._gateway is None:
            self._gateway = LiteLLMGatewayAdapter()
        return self._gateway

    def _with_provider_prefix(self, request: ModelRequest) -> ModelRequest:
        catalog = PROVIDER_MODEL_CATALOG.get(self.provider_name, {})
        if request.model in catalog:
            litellm_model = catalog[request.model]["litellm_model"]
        elif "/" in request.model:
            litellm_model = request.model
        else:
            litellm_model = f"{self.provider_name}/{request.model}"
        meta = dict(request.metadata)
        meta.setdefault("litellm_model", litellm_model)
        return request.model_copy(update={"metadata": meta})

    async def generate(self, request: ModelRequest) -> ModelResponse:
        return await self._get_gateway().generate(self._with_provider_prefix(request))

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamChunk]:
        async for chunk in self._get_gateway().stream(self._with_provider_prefix(request)):
            yield chunk

    async def _http_get(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
        if self._http_client is not None:
            return await self._http_client.get(url, headers=headers or {}, timeout=self.timeout_seconds)
        async with httpx.AsyncClient() as client:
            return await client.get(url, headers=headers or {}, timeout=self.timeout_seconds)

    def _build_static_capabilities(
        self,
        *,
        models: list[str] | None = None,
        verified: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> ProviderCapabilities:
        catalog = PROVIDER_MODEL_CATALOG.get(self.provider_name, {})
        model_names = models if models is not None else list(catalog.keys())
        pricing: dict[str, dict[str, float]] = {}
        context_windows: dict[str, int] = {}
        supports_vision = False
        supports_structured = False
        supports_tools = False

        for key, info in catalog.items():
            pricing[key] = {
                "input": float(info["cost_per_1k_input"]),
                "output": float(info["cost_per_1k_output"]),
            }
            context_windows[key] = int(info["context_window"])
            supports_vision = supports_vision or bool(info["supports_vision"])
            supports_structured = supports_structured or bool(info["supports_structured_output"])
            supports_tools = supports_tools or ("tool_calling" in info["capabilities"])

        return ProviderCapabilities(
            provider=self.provider_name,
            models=model_names,
            supports_streaming=True,
            supports_vision=supports_vision,
            supports_structured_output=supports_structured,
            supports_tool_calling=supports_tools,
            is_local=self.is_local,
            verified=verified,
            pricing=pricing,
            context_windows=context_windows,
            metadata=metadata or {},
        )


class OpenAIAdapter(_BaseGatewayBackedAdapter):
    """OpenAI provider adapter for capability metadata and real health verification."""

    provider_name = "openai"
    is_local = False

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        litellm_base_url: str | None = None,
        probe_via_litellm: bool = False,
        gateway: LiteLLMGatewayAdapter | None = None,
        http_client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 5.0,
    ) -> None:
        super().__init__(gateway=gateway, http_client=http_client, timeout_seconds=timeout_seconds)
        self.api_key = (api_key if api_key is not None else os.getenv("OPENAI_API_KEY", "")).strip()
        self.base_url = (base_url or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com").rstrip("/")
        self.litellm_base_url = (litellm_base_url or os.getenv("LITELLM_BASE_URL") or "").rstrip("/")
        self.probe_via_litellm = probe_via_litellm

    @staticmethod
    def _is_placeholder_key(key: str) -> bool:
        lowered = key.lower()
        return not key or "changeme" in lowered or "your-" in lowered or lowered == "sk-..."

    async def health_check(self) -> ProviderHealth:
        if self._is_placeholder_key(self.api_key):
            return ProviderHealth(
                provider=self.provider_name,
                status="unconfigured",
                error="OPENAI_API_KEY is not configured",
            )

        start = time.perf_counter()
        if self.probe_via_litellm and self.litellm_base_url:
            url = f"{self.litellm_base_url}/health"
            headers = {"Authorization": f"Bearer {os.getenv('LITELLM_MASTER_KEY', '')}"}
        else:
            url = f"{self.base_url}/v1/models"
            headers = {"Authorization": f"Bearer {self.api_key}"}

        try:
            resp = await self._http_get(url, headers=headers)
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            rate_rem_raw = resp.headers.get("x-ratelimit-remaining-requests")
            rate_rem = int(rate_rem_raw) if rate_rem_raw and rate_rem_raw.isdigit() else None

            if resp.status_code == 200:
                data = resp.json() if resp.content else {}
                models = [
                    str(item["id"])
                    for item in (data.get("data") or [])
                    if isinstance(item, dict) and item.get("id")
                ]
                return ProviderHealth(
                    provider=self.provider_name,
                    status="online",
                    latency_ms=latency_ms,
                    available_models=models,
                    rate_limit_remaining=rate_rem,
                )
            if resp.status_code in (401, 403):
                return ProviderHealth(
                    provider=self.provider_name,
                    status="unconfigured",
                    latency_ms=latency_ms,
                    error=f"OpenAI credentials rejected (HTTP {resp.status_code})",
                )
            if resp.status_code == 429:
                return ProviderHealth(
                    provider=self.provider_name,
                    status="degraded",
                    latency_ms=latency_ms,
                    rate_limit_remaining=0 if rate_rem is None else rate_rem,
                    error="OpenAI rate limit exceeded (HTTP 429)",
                )
            return ProviderHealth(
                provider=self.provider_name,
                status="degraded",
                latency_ms=latency_ms,
                error=f"OpenAI probe returned HTTP {resp.status_code}",
            )
        except httpx.HTTPError as exc:
            return ProviderHealth(
                provider=self.provider_name,
                status="offline",
                latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
                error=str(exc),
            )

    async def get_capabilities(self) -> ProviderCapabilities:
        health = await self.health_check()
        if health.status == "online" and health.available_models:
            return self._build_static_capabilities(
                models=health.available_models,
                verified=True,
                metadata={"health_status": health.status},
            )
        return self._build_static_capabilities(
            verified=health.status == "online",
            metadata={"health_status": health.status},
        )


class AnthropicAdapter(_BaseGatewayBackedAdapter):
    """Anthropic provider adapter for capability metadata and real health verification."""

    provider_name = "anthropic"
    is_local = False

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        litellm_base_url: str | None = None,
        probe_via_litellm: bool = False,
        gateway: LiteLLMGatewayAdapter | None = None,
        http_client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 5.0,
    ) -> None:
        super().__init__(gateway=gateway, http_client=http_client, timeout_seconds=timeout_seconds)
        self.api_key = (api_key if api_key is not None else os.getenv("ANTHROPIC_API_KEY", "")).strip()
        self.base_url = (base_url or os.getenv("ANTHROPIC_BASE_URL") or "https://api.anthropic.com").rstrip("/")
        self.litellm_base_url = (litellm_base_url or os.getenv("LITELLM_BASE_URL") or "").rstrip("/")
        self.probe_via_litellm = probe_via_litellm

    @staticmethod
    def _is_placeholder_key(key: str) -> bool:
        lowered = key.lower()
        return not key or "changeme" in lowered or "your-" in lowered

    async def health_check(self) -> ProviderHealth:
        if self._is_placeholder_key(self.api_key):
            return ProviderHealth(
                provider=self.provider_name,
                status="unconfigured",
                error="ANTHROPIC_API_KEY is not configured",
            )

        start = time.perf_counter()
        if self.probe_via_litellm and self.litellm_base_url:
            url = f"{self.litellm_base_url}/health"
            headers = {"Authorization": f"Bearer {os.getenv('LITELLM_MASTER_KEY', '')}"}
        else:
            url = f"{self.base_url}/v1/models"
            headers = {
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
            }

        try:
            resp = await self._http_get(url, headers=headers)
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            rate_rem_raw = resp.headers.get("anthropic-ratelimit-requests-remaining")
            rate_rem = int(rate_rem_raw) if rate_rem_raw and rate_rem_raw.isdigit() else None

            if resp.status_code == 200:
                data = resp.json() if resp.content else {}
                models = [
                    str(item["id"])
                    for item in (data.get("data") or [])
                    if isinstance(item, dict) and item.get("id")
                ]
                return ProviderHealth(
                    provider=self.provider_name,
                    status="online",
                    latency_ms=latency_ms,
                    available_models=models,
                    rate_limit_remaining=rate_rem,
                )
            if resp.status_code in (401, 403):
                return ProviderHealth(
                    provider=self.provider_name,
                    status="unconfigured",
                    latency_ms=latency_ms,
                    error=f"Anthropic credentials rejected (HTTP {resp.status_code})",
                )
            if resp.status_code == 429:
                return ProviderHealth(
                    provider=self.provider_name,
                    status="degraded",
                    latency_ms=latency_ms,
                    rate_limit_remaining=0 if rate_rem is None else rate_rem,
                    error="Anthropic rate limit exceeded (HTTP 429)",
                )
            return ProviderHealth(
                provider=self.provider_name,
                status="degraded",
                latency_ms=latency_ms,
                error=f"Anthropic probe returned HTTP {resp.status_code}",
            )
        except httpx.HTTPError as exc:
            return ProviderHealth(
                provider=self.provider_name,
                status="offline",
                latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
                error=str(exc),
            )

    async def get_capabilities(self) -> ProviderCapabilities:
        health = await self.health_check()
        if health.status == "online" and health.available_models:
            return self._build_static_capabilities(
                models=health.available_models,
                verified=True,
                metadata={"health_status": health.status},
            )
        return self._build_static_capabilities(
            verified=health.status == "online",
            metadata={"health_status": health.status},
        )


class OllamaAdapter(_BaseGatewayBackedAdapter):
    """Ollama local LLM provider adapter checking /api/tags."""

    provider_name = "ollama"
    is_local = True

    def __init__(
        self,
        *,
        base_url: str | None = None,
        gateway: LiteLLMGatewayAdapter | None = None,
        http_client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 3.0,
    ) -> None:
        super().__init__(gateway=gateway, http_client=http_client, timeout_seconds=timeout_seconds)
        self.base_url = (base_url or os.getenv("OLLAMA_HOST") or os.getenv("OLLAMA_API_BASE") or "http://localhost:11434").rstrip("/")

    async def health_check(self) -> ProviderHealth:
        start = time.perf_counter()
        url = f"{self.base_url}/api/tags"
        try:
            resp = await self._http_get(url)
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            if resp.status_code == 200:
                data = resp.json() if resp.content else {}
                models = [
                    str(item["name"])
                    for item in (data.get("models") or [])
                    if isinstance(item, dict) and item.get("name")
                ]
                return ProviderHealth(
                    provider=self.provider_name,
                    status="online",
                    latency_ms=latency_ms,
                    available_models=models,
                    details={"model_count": len(models)},
                )
            return ProviderHealth(
                provider=self.provider_name,
                status="degraded",
                latency_ms=latency_ms,
                error=f"Ollama /api/tags returned HTTP {resp.status_code}",
            )
        except httpx.HTTPError as exc:
            return ProviderHealth(
                provider=self.provider_name,
                status="offline",
                latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
                error=str(exc),
            )

    async def get_capabilities(self) -> ProviderCapabilities:
        health = await self.health_check()
        if health.status == "online":
            return self._build_static_capabilities(
                models=health.available_models,
                verified=True,
                metadata={"health_status": health.status, "base_url": self.base_url},
            )
        return self._build_static_capabilities(
            verified=False,
            metadata={"health_status": health.status, "base_url": self.base_url},
        )
