"""Nexus OS — LiteLLM Central Gateway Adapter (Steps 2.1 & 2.3)."""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import yaml

from packages.provider_adapters.base import (
    ModelProvider,
    ModelRequest,
    ModelResponse,
    ModelStreamChunk,
    ProviderAuthenticationError,
    ProviderCapabilities,
    ProviderError,
    ProviderHealth,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _default_litellm_config_path() -> Path:
    return Path(__file__).resolve().parents[2] / "infrastructure" / "litellm" / "config.yaml"


def _extract_attr_or_key(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _parse_config_yaml(config_path: Path | None) -> tuple[dict[str, str], dict[str, list[str]], dict[str, Any]]:
    """Parse model aliases, fallback groups, and router settings from LiteLLM config.yaml."""
    if config_path is None or not config_path.is_file():
        return {}, {}, {}
    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}, {}, {}

    aliases: dict[str, str] = {}
    for entry in raw.get("model_list") or []:
        if not isinstance(entry, dict):
            continue
        name = entry.get("model_name")
        params = entry.get("litellm_params") or {}
        litellm_model = params.get("model")
        if isinstance(name, str) and isinstance(litellm_model, str):
            aliases[name] = litellm_model

    router_settings = raw.get("router_settings") or {}
    fallbacks: dict[str, list[str]] = {}
    for item in router_settings.get("fallbacks") or []:
        if isinstance(item, dict):
            for primary, targets in item.items():
                if isinstance(primary, str) and isinstance(targets, list):
                    fallbacks[primary] = [str(t) for t in targets]
    return aliases, fallbacks, router_settings if isinstance(router_settings, dict) else {}


class LiteLLMGatewayAdapter(ModelProvider):
    """Central Model Gateway routing completions & streams through LiteLLM."""

    provider_name = "litellm"

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        config_path: str | Path | None = None,
        use_proxy: bool | None = None,
        num_retries: int | None = None,
        cooldown_seconds: float | None = None,
        timeout_seconds: float | None = None,
        retry_backoff_seconds: float = 0.05,
        fallback_groups: dict[str, list[str]] | None = None,
        model_aliases: dict[str, str] | None = None,
        http_client: httpx.AsyncClient | None = None,
        acompletion_fn: Callable[..., Awaitable[Any]] | None = None,
    ) -> None:
        resolved_config = Path(config_path) if config_path else _default_litellm_config_path()
        cfg_aliases, cfg_fallbacks, router_settings = _parse_config_yaml(resolved_config)

        self.config_path = resolved_config
        self.base_url = (base_url or os.getenv("LITELLM_BASE_URL") or "http://localhost:4000").rstrip("/")
        self.api_key = api_key if api_key is not None else os.getenv("LITELLM_MASTER_KEY", "")
        self.num_retries = (
            num_retries if num_retries is not None else int(router_settings.get("num_retries", 2))
        )
        self.cooldown_seconds = (
            cooldown_seconds
            if cooldown_seconds is not None
            else float(router_settings.get("cooldown_time", 60.0))
        )
        self.timeout_seconds = (
            timeout_seconds if timeout_seconds is not None else float(router_settings.get("timeout", 60.0))
        )
        self.retry_backoff_seconds = retry_backoff_seconds
        self.fallback_groups: dict[str, list[str]] = (
            dict(fallback_groups) if fallback_groups is not None else dict(cfg_fallbacks)
        )
        self.model_aliases: dict[str, str] = (
            {**cfg_aliases, **model_aliases} if model_aliases is not None else dict(cfg_aliases)
        )
        self._http_client = http_client
        self._acompletion_fn = acompletion_fn

        if use_proxy is not None:
            self.use_proxy = use_proxy
        elif acompletion_fn is not None:
            self.use_proxy = False
        elif base_url is not None:
            self.use_proxy = True
        else:
            self.use_proxy = self._import_litellm_acompletion() is None

        self._cooldowns: dict[str, datetime] = {}

    @staticmethod
    def _import_litellm_acompletion() -> Callable[..., Awaitable[Any]] | None:
        try:
            import litellm  # type: ignore[import-not-found]

            return getattr(litellm, "acompletion", None)
        except ImportError:
            return None

    def is_in_cooldown(self, model: str) -> bool:
        until = self._cooldowns.get(model)
        if until is None:
            return False
        if _utc_now() >= until:
            self._cooldowns.pop(model, None)
            return False
        return True

    def get_cooldown_until(self, model: str) -> datetime | None:
        if not self.is_in_cooldown(model):
            return None
        return self._cooldowns.get(model)

    def record_failure(self, model: str, cooldown_seconds: float | None = None) -> datetime:
        duration = self.cooldown_seconds if cooldown_seconds is None else cooldown_seconds
        until = _utc_now() + timedelta(seconds=max(0.0, duration))
        self._cooldowns[model] = until
        return until

    def record_success(self, model: str) -> None:
        self._cooldowns.pop(model, None)

    def clear_cooldown(self, model: str) -> None:
        self._cooldowns.pop(model, None)

    def resolve_candidates(self, primary_model: str, explicit_fallbacks: list[str] | None = None) -> list[str]:
        """Build deduplicated candidate chain skipping models currently in cooldown when alternatives exist."""
        raw_chain = [primary_model]
        if explicit_fallbacks:
            raw_chain.extend(explicit_fallbacks)
        raw_chain.extend(self.fallback_groups.get(primary_model, []))

        deduped: list[str] = []
        for item in raw_chain:
            if item and item not in deduped:
                deduped.append(item)

        active = [m for m in deduped if not self.is_in_cooldown(m)]
        return active if active else deduped

    def _resolve_sdk_model(self, model: str, request: ModelRequest) -> str:
        meta_model = request.metadata.get("litellm_model")
        if isinstance(meta_model, str) and meta_model:
            return meta_model
        return self.model_aliases.get(model, model)

    def _build_payload(self, model: str, request: ModelRequest, *, stream: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": request.normalized_messages(),
            "temperature": request.temperature,
            "stream": stream,
        }
        if request.max_tokens is not None:
            payload["max_tokens"] = request.max_tokens
        if request.tools:
            payload["tools"] = request.tools
        if request.tool_choice is not None:
            payload["tool_choice"] = request.tool_choice
        resp_fmt = request.serialized_response_format()
        if resp_fmt is not None:
            payload["response_format"] = resp_fmt
        if request.user:
            payload["user"] = request.user
        return payload

    def _auth_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _proxy_timeout(self, request: ModelRequest | None = None) -> httpx.Timeout:
        total = (request.timeout_seconds if request is not None else None) or self.timeout_seconds
        return httpx.Timeout(total, connect=min(2.0, total))

    async def _call_proxy_completion(self, candidate_model: str, request: ModelRequest) -> dict[str, Any]:
        payload = self._build_payload(candidate_model, request, stream=False)
        timeout = self._proxy_timeout(request)
        url = f"{self.base_url}/v1/chat/completions"

        async def _send(client: httpx.AsyncClient) -> dict[str, Any]:
            resp = await client.post(url, json=payload, headers=self._auth_headers(), timeout=timeout)
            if resp.status_code in (401, 403):
                raise ProviderAuthenticationError(
                    f"LiteLLM authentication failed ({resp.status_code})",
                    provider="litellm",
                    status_code=resp.status_code,
                )
            if resp.status_code == 429:
                raise ProviderRateLimitError(
                    "LiteLLM rate limit exceeded (429)",
                    provider="litellm",
                    status_code=429,
                )
            if resp.status_code >= 400:
                raise ProviderUnavailableError(
                    f"LiteLLM HTTP {resp.status_code}: {resp.text[:250]}",
                    provider="litellm",
                    status_code=resp.status_code,
                )
            return resp.json()

        try:
            if self._http_client is not None:
                return await _send(self._http_client)
            async with httpx.AsyncClient() as client:
                return await _send(client)
        except ProviderError:
            raise
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(f"LiteLLM request timed out: {exc}", provider="litellm") from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError(f"LiteLLM proxy unreachable: {exc}", provider="litellm") from exc

    async def _call_sdk_completion(self, candidate_model: str, request: ModelRequest) -> Any:
        fn = self._acompletion_fn or self._import_litellm_acompletion()
        if fn is None:
            raise ProviderUnavailableError(
                "litellm Python package is not installed and proxy mode is disabled",
                provider="litellm",
            )
        sdk_model = self._resolve_sdk_model(candidate_model, request)
        payload = self._build_payload(sdk_model, request, stream=False)
        payload["timeout"] = request.timeout_seconds or self.timeout_seconds
        return await fn(**payload)

    def _parse_completion_response(
        self,
        raw: Any,
        *,
        model: str,
        latency_ms: float,
        fallback_used: bool,
        attempted_models: list[str],
    ) -> ModelResponse:
        choices = _extract_attr_or_key(raw, "choices", []) or []
        first_choice = choices[0] if choices else {}
        message = _extract_attr_or_key(first_choice, "message", {}) or {}
        content = _extract_attr_or_key(message, "content", "") or ""
        finish_reason = _extract_attr_or_key(first_choice, "finish_reason", "stop")

        raw_tool_calls = _extract_attr_or_key(message, "tool_calls", None) or []
        tool_calls: list[dict[str, Any]] = []
        for tc in raw_tool_calls:
            if isinstance(tc, dict):
                tool_calls.append(tc)
            elif hasattr(tc, "model_dump"):
                tool_calls.append(tc.model_dump())
            else:
                fn_obj = getattr(tc, "function", None)
                tool_calls.append(
                    {
                        "id": getattr(tc, "id", None),
                        "type": getattr(tc, "type", "function"),
                        "function": {
                            "name": getattr(fn_obj, "name", None),
                            "arguments": getattr(fn_obj, "arguments", None),
                        }
                        if fn_obj is not None
                        else {},
                    }
                )

        usage = _extract_attr_or_key(raw, "usage", {}) or {}
        prompt_tokens = int(_extract_attr_or_key(usage, "prompt_tokens", 0) or 0)
        completion_tokens = int(_extract_attr_or_key(usage, "completion_tokens", 0) or 0)
        total_tokens = int(
            _extract_attr_or_key(usage, "total_tokens", prompt_tokens + completion_tokens)
            or (prompt_tokens + completion_tokens)
        )

        hidden_params = _extract_attr_or_key(raw, "_hidden_params", {}) or {}
        cost_usd = float(
            _extract_attr_or_key(raw, "cost_usd", 0.0)
            or _extract_attr_or_key(hidden_params, "response_cost", 0.0)
            or 0.0
        )

        raw_dict = raw if isinstance(raw, dict) else (raw.model_dump() if hasattr(raw, "model_dump") else {})
        provider_prefix = self.model_aliases.get(model, model).split("/")[0] if "/" in self.model_aliases.get(model, model) else "litellm"

        return ModelResponse(
            model=model,
            provider=provider_prefix,
            content=content,
            finish_reason=finish_reason,
            tool_calls=tool_calls,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            cost_usd=cost_usd,
            latency_ms=round(latency_ms, 2),
            fallback_used=fallback_used,
            attempted_models=attempted_models,
            raw=raw_dict,
        )

    async def generate(self, request: ModelRequest) -> ModelResponse:
        """Route completion request through LiteLLM with retries, cooldowns, and fallback groups."""
        explicit_fallbacks = request.metadata.get("fallback_models")
        candidates = self.resolve_candidates(
            request.model,
            explicit_fallbacks if isinstance(explicit_fallbacks, list) else None,
        )
        attempted: list[str] = []
        errors: list[str] = []

        for idx, candidate in enumerate(candidates):
            attempted.append(candidate)
            for attempt in range(self.num_retries + 1):
                start = time.perf_counter()
                try:
                    if not self.use_proxy and (self._acompletion_fn is not None or self._import_litellm_acompletion() is not None):
                        raw = await self._call_sdk_completion(candidate, request)
                    else:
                        raw = await self._call_proxy_completion(candidate, request)

                    latency_ms = (time.perf_counter() - start) * 1000.0
                    self.record_success(candidate)
                    return self._parse_completion_response(
                        raw,
                        model=candidate,
                        latency_ms=latency_ms,
                        fallback_used=idx > 0,
                        attempted_models=list(attempted),
                    )
                except ProviderAuthenticationError as exc:
                    errors.append(f"{candidate}: {exc}")
                    self.record_failure(candidate)
                    break
                except Exception as exc:
                    errors.append(f"{candidate}[try {attempt + 1}]: {exc}")
                    if isinstance(exc.__cause__, (httpx.ConnectError, httpx.ConnectTimeout)):
                        self.record_failure(candidate)
                        if self.use_proxy:
                            raise ProviderUnavailableError(
                                f"LiteLLM proxy unreachable at {self.base_url}: {exc}",
                                provider="litellm",
                            ) from exc
                        break
                    if attempt < self.num_retries:
                        if self.retry_backoff_seconds > 0:
                            await asyncio.sleep(self.retry_backoff_seconds * (attempt + 1))
                        continue
                    self.record_failure(candidate)

        raise ProviderUnavailableError(
            f"All model candidates failed ({'; '.join(errors)})",
            provider="litellm",
        )

    async def _stream_proxy(self, candidate_model: str, request: ModelRequest) -> AsyncIterator[ModelStreamChunk]:
        payload = self._build_payload(candidate_model, request, stream=True)
        timeout = self._proxy_timeout(request)
        url = f"{self.base_url}/v1/chat/completions"

        async def _iter_client(client: httpx.AsyncClient) -> AsyncIterator[ModelStreamChunk]:
            async with client.stream(
                "POST", url, json=payload, headers=self._auth_headers(), timeout=timeout
            ) as resp:
                if resp.status_code in (401, 403):
                    raise ProviderAuthenticationError(
                        f"LiteLLM auth failed ({resp.status_code})", provider="litellm", status_code=resp.status_code
                    )
                if resp.status_code == 429:
                    raise ProviderRateLimitError("LiteLLM rate limit exceeded", provider="litellm", status_code=429)
                if resp.status_code >= 400:
                    body = await resp.aread()
                    raise ProviderUnavailableError(
                        f"LiteLLM HTTP {resp.status_code}: {body.decode('utf-8', 'ignore')[:200]}",
                        provider="litellm",
                        status_code=resp.status_code,
                    )
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    cleaned = line.strip()
                    if not cleaned.startswith("data:"):
                        continue
                    data_str = cleaned[5:].strip()
                    if data_str == "[DONE]":
                        yield ModelStreamChunk(model=candidate_model, delta="", is_final=True)
                        break
                    try:
                        chunk_json = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    yield self._parse_stream_chunk(chunk_json, candidate_model)

        try:
            if self._http_client is not None:
                async for chunk in _iter_client(self._http_client):
                    yield chunk
            else:
                async with httpx.AsyncClient() as client:
                    async for chunk in _iter_client(client):
                        yield chunk
        except ProviderError:
            raise
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(f"LiteLLM stream timed out: {exc}", provider="litellm") from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError(f"LiteLLM proxy stream failed: {exc}", provider="litellm") from exc

    async def _stream_sdk(self, candidate_model: str, request: ModelRequest) -> AsyncIterator[ModelStreamChunk]:
        fn = self._acompletion_fn or self._import_litellm_acompletion()
        if fn is None:
            raise ProviderUnavailableError("litellm package not available", provider="litellm")
        sdk_model = self._resolve_sdk_model(candidate_model, request)
        payload = self._build_payload(sdk_model, request, stream=True)
        payload["timeout"] = request.timeout_seconds or self.timeout_seconds
        stream_iter = await fn(**payload)
        async for raw_chunk in stream_iter:
            yield self._parse_stream_chunk(raw_chunk, candidate_model)

    def _parse_stream_chunk(self, raw_chunk: Any, model: str) -> ModelStreamChunk:
        choices = _extract_attr_or_key(raw_chunk, "choices", []) or []
        first = choices[0] if choices else {}
        delta_obj = _extract_attr_or_key(first, "delta", {}) or {}
        delta_text = _extract_attr_or_key(delta_obj, "content", "") or ""
        finish_reason = _extract_attr_or_key(first, "finish_reason", None)
        usage = _extract_attr_or_key(raw_chunk, "usage", {}) or {}
        prompt_tokens = int(_extract_attr_or_key(usage, "prompt_tokens", 0) or 0)
        completion_tokens = int(_extract_attr_or_key(usage, "completion_tokens", 0) or 0)
        total_tokens = int(_extract_attr_or_key(usage, "total_tokens", prompt_tokens + completion_tokens) or 0)
        raw_dict = raw_chunk if isinstance(raw_chunk, dict) else (
            raw_chunk.model_dump() if hasattr(raw_chunk, "model_dump") else {}
        )
        return ModelStreamChunk(
            model=model,
            delta=delta_text,
            finish_reason=finish_reason,
            is_final=finish_reason is not None,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            raw=raw_dict,
        )

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamChunk]:
        """Stream completion chunks through LiteLLM with fallback on failure before output."""
        explicit_fallbacks = request.metadata.get("fallback_models")
        candidates = self.resolve_candidates(
            request.model,
            explicit_fallbacks if isinstance(explicit_fallbacks, list) else None,
        )
        errors: list[str] = []

        for candidate in candidates:
            yielded_any = False
            try:
                if not self.use_proxy and (self._acompletion_fn is not None or self._import_litellm_acompletion() is not None):
                    iterator = self._stream_sdk(candidate, request)
                else:
                    iterator = self._stream_proxy(candidate, request)

                async for chunk in iterator:
                    yielded_any = True
                    yield chunk

                self.record_success(candidate)
                return
            except Exception as exc:
                errors.append(f"{candidate}: {exc}")
                self.record_failure(candidate)
                if yielded_any:
                    raise ProviderUnavailableError(
                        f"Stream interrupted on {candidate}: {exc}", provider="litellm"
                    ) from exc

        raise ProviderUnavailableError(
            f"All streaming model candidates failed ({'; '.join(errors)})",
            provider="litellm",
        )

    async def health_check(self) -> ProviderHealth:
        """Probe LiteLLM proxy health endpoints without faking online status."""
        if not self.use_proxy and (self._acompletion_fn is not None or self._import_litellm_acompletion() is not None):
            return ProviderHealth(
                provider=self.provider_name,
                status="online",
                latency_ms=0.0,
                available_models=list(self.model_aliases.keys()),
                details={"mode": "sdk"},
            )

        start = time.perf_counter()

        async def _probe(client: httpx.AsyncClient) -> ProviderHealth:
            for endpoint in ("/health/liveliness", "/health"):
                try:
                    resp = await client.get(
                        f"{self.base_url}{endpoint}",
                        headers=self._auth_headers(),
                        timeout=httpx.Timeout(5.0, connect=2.0),
                    )
                    latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
                    if resp.status_code == 200:
                        return ProviderHealth(
                            provider=self.provider_name,
                            status="online",
                            latency_ms=latency_ms,
                            available_models=list(self.model_aliases.keys()),
                            details={"endpoint": endpoint},
                        )
                    if resp.status_code in (401, 403):
                        return ProviderHealth(
                            provider=self.provider_name,
                            status="unconfigured",
                            latency_ms=latency_ms,
                            error=f"LiteLLM auth rejected ({resp.status_code})",
                        )
                    return ProviderHealth(
                        provider=self.provider_name,
                        status="degraded",
                        latency_ms=latency_ms,
                        error=f"LiteLLM returned HTTP {resp.status_code}",
                    )
                except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                    last_err = str(exc)
                    break
                except httpx.HTTPError as exc:
                    last_err = str(exc)
            return ProviderHealth(
                provider=self.provider_name,
                status="offline",
                latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
                error=last_err,
            )

        if self._http_client is not None:
            return await _probe(self._http_client)
        async with httpx.AsyncClient() as client:
            return await _probe(client)

    async def get_capabilities(self) -> ProviderCapabilities:
        """Query LiteLLM /model/info when available, falling back to config.yaml catalog."""
        models = list(self.model_aliases.keys())
        verified = False

        async def _fetch_info(client: httpx.AsyncClient) -> list[str] | None:
            try:
                resp = await client.get(
                    f"{self.base_url}/model/info",
                    headers=self._auth_headers(),
                    timeout=httpx.Timeout(5.0, connect=2.0),
                )
                if resp.status_code == 200:
                    data = resp.json()
                    items = data.get("data") if isinstance(data, dict) else data
                    if isinstance(items, list):
                        found = []
                        for item in items:
                            if isinstance(item, dict) and item.get("model_name"):
                                found.append(str(item["model_name"]))
                        return found
            except httpx.HTTPError:
                return None
            return None

        live_models: list[str] | None = None
        if self._http_client is not None:
            live_models = await _fetch_info(self._http_client)
        else:
            async with httpx.AsyncClient() as client:
                live_models = await _fetch_info(client)

        if live_models:
            models = live_models
            verified = True

        return ProviderCapabilities(
            provider=self.provider_name,
            models=models,
            supports_streaming=True,
            supports_vision=True,
            supports_structured_output=True,
            supports_tool_calling=True,
            is_local=False,
            verified=verified,
            metadata={"fallback_groups": self.fallback_groups},
        )
