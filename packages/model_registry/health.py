"""Nexus OS — Live Model Health Monitor & Cooldown Tracker (Step 2.4)."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from packages.model_registry.models import HealthStatus, ModelConfig, ModelHealthState
from packages.provider_adapters.base import ModelProvider, ProviderHealth
from packages.provider_adapters.providers import (
    AnthropicAdapter,
    OllamaAdapter,
    OpenAIAdapter,
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _ollama_model_present(model: ModelConfig, available_models: list[str]) -> bool:
    candidates = {model.model_name, model.model_id}
    expanded: set[str] = set()
    for c in candidates:
        expanded.add(c)
        if ":" not in c:
            expanded.add(f"{c}:latest")
        elif c.endswith(":latest"):
            expanded.add(c[:-7])
    normalized_avail = set(available_models)
    for avail in available_models:
        if avail.endswith(":latest"):
            normalized_avail.add(avail[:-7])
    return bool(expanded & normalized_avail)


class HealthMonitor:
    """Tracks live health, latency, error counts, rate limits, and cooldowns per model."""

    def __init__(
        self,
        *,
        adapters: dict[str, ModelProvider] | None = None,
        cooldown_seconds: float = 60.0,
        failure_threshold: int = 3,
        degraded_latency_ms: float = 5000.0,
    ) -> None:
        self._adapters: dict[str, ModelProvider] = adapters if adapters is not None else {
            "openai": OpenAIAdapter(),
            "anthropic": AnthropicAdapter(),
            "ollama": OllamaAdapter(),
        }
        self.cooldown_seconds = cooldown_seconds
        self.failure_threshold = failure_threshold
        self.degraded_latency_ms = degraded_latency_ms
        self._states: dict[str, ModelHealthState] = {}

    def register_adapter(self, provider: str, adapter: ModelProvider) -> None:
        """Register or replace a provider adapter used for live health probes."""
        self._adapters[provider] = adapter

    def ensure_registered(self, model_id: str) -> ModelHealthState:
        """Ensure a model has a health entry initialized to 'unknown' (never 'online')."""
        if model_id not in self._states:
            self._states[model_id] = ModelHealthState(model_id=model_id, status="unknown")
        return self._states[model_id]

    def get_state(self, model_id: str) -> ModelHealthState:
        """Return current health state for a model (defaults to status='unknown')."""
        return self.ensure_registered(model_id)

    def get_all_states(self) -> dict[str, ModelHealthState]:
        """Return all tracked model health states."""
        return dict(self._states)

    def is_in_cooldown(self, model_id: str) -> bool:
        """Return True if the model is currently in an active cooldown window."""
        state = self._states.get(model_id)
        if state is None or state.cooldown_until is None:
            return False
        if _utc_now() >= state.cooldown_until:
            self._states[model_id] = state.model_copy(update={"cooldown_until": None})
            return False
        return True

    def is_available(self, model_id: str, *, allow_unknown: bool = True) -> bool:
        """Check whether a model is eligible for routing based on live health & cooldown."""
        if self.is_in_cooldown(model_id):
            return False
        state = self.get_state(model_id)
        if state.status in ("offline", "unconfigured"):
            return False
        if state.status == "unknown":
            return allow_unknown
        return True

    def record_success(
        self,
        model_id: str,
        *,
        latency_ms: float,
        rate_limit_remaining: int | None = None,
    ) -> ModelHealthState:
        """Update health state after a successful probe or model completion."""
        now = _utc_now()
        current = self.ensure_registered(model_id)
        new_status: HealthStatus = "degraded" if latency_ms > self.degraded_latency_ms else "online"
        updated = current.model_copy(
            update={
                "status": new_status,
                "latency_ms": round(latency_ms, 2),
                "consecutive_failures": 0,
                "rate_limit_remaining": (
                    rate_limit_remaining if rate_limit_remaining is not None else current.rate_limit_remaining
                ),
                "last_checked_at": now,
                "cooldown_until": None,
                "last_error": None,
            }
        )
        self._states[model_id] = updated
        return updated

    def record_failure(
        self,
        model_id: str,
        *,
        error: str,
        status: HealthStatus | None = None,
        cooldown_seconds: float | None = None,
        latency_ms: float | None = None,
        rate_limit_remaining: int | None = None,
    ) -> ModelHealthState:
        """Update health state after a failed probe or completion, applying cooldown."""
        now = _utc_now()
        current = self.ensure_registered(model_id)
        consecutive = current.consecutive_failures + 1
        total_errors = current.error_count + 1

        resolved_status: HealthStatus
        if status is not None:
            resolved_status = status
        elif consecutive >= self.failure_threshold:
            resolved_status = "offline"
        else:
            resolved_status = "degraded"

        duration = self.cooldown_seconds if cooldown_seconds is None else cooldown_seconds
        cooldown_until = now + timedelta(seconds=duration) if duration > 0 and resolved_status != "unconfigured" else None

        updated = current.model_copy(
            update={
                "status": resolved_status,
                "latency_ms": round(latency_ms, 2) if latency_ms is not None else current.latency_ms,
                "error_count": total_errors,
                "consecutive_failures": consecutive,
                "rate_limit_remaining": (
                    rate_limit_remaining if rate_limit_remaining is not None else current.rate_limit_remaining
                ),
                "last_checked_at": now,
                "cooldown_until": cooldown_until,
                "last_error": error,
            }
        )
        self._states[model_id] = updated
        return updated

    def _apply_provider_health(self, model: ModelConfig, probe: ProviderHealth) -> ModelHealthState:
        now = _utc_now()
        current = self.ensure_registered(model.model_id)

        if probe.status == "online":
            if model.provider == "ollama" and not _ollama_model_present(model, probe.available_models):
                return self.record_failure(
                    model.model_id,
                    error=f"Model '{model.model_name}' not pulled in Ollama",
                    status="offline",
                    cooldown_seconds=0.0,
                    latency_ms=probe.latency_ms,
                )
            return self.record_success(
                model.model_id,
                latency_ms=probe.latency_ms or 0.0,
                rate_limit_remaining=probe.rate_limit_remaining,
            )

        if probe.status == "unconfigured":
            updated = current.model_copy(
                update={
                    "status": "unconfigured",
                    "latency_ms": probe.latency_ms,
                    "last_checked_at": now,
                    "cooldown_until": None,
                    "last_error": probe.error or f"{model.provider} API key not configured",
                }
            )
            self._states[model.model_id] = updated
            return updated

        if probe.status == "degraded":
            return self.record_failure(
                model.model_id,
                error=probe.error or f"{model.provider} degraded",
                status="degraded",
                latency_ms=probe.latency_ms,
                rate_limit_remaining=probe.rate_limit_remaining,
            )

        if probe.status == "offline":
            return self.record_failure(
                model.model_id,
                error=probe.error or f"{model.provider} unreachable",
                status="offline",
                latency_ms=probe.latency_ms,
            )

        updated = current.model_copy(update={"status": "unknown", "last_checked_at": now})
        self._states[model.model_id] = updated
        return updated

    async def check_model(self, model: ModelConfig) -> ModelHealthState:
        """Probe the model's provider adapter and update real health state."""
        adapter = self._adapters.get(model.provider)
        if adapter is None:
            return self.ensure_registered(model.model_id)
        probe = await adapter.health_check()
        return self._apply_provider_health(model, probe)

    async def check_all(self, models: Iterable[ModelConfig]) -> dict[str, ModelHealthState]:
        """Run one probe per provider and update health state for all provided models."""
        model_list = list(models)
        provider_probes: dict[str, ProviderHealth] = {}
        results: dict[str, ModelHealthState] = {}

        for model in model_list:
            if model.provider not in provider_probes:
                adapter = self._adapters.get(model.provider)
                if adapter is not None:
                    provider_probes[model.provider] = await adapter.health_check()
            probe = provider_probes.get(model.provider)
            if probe is None:
                results[model.model_id] = self.ensure_registered(model.model_id)
            else:
                results[model.model_id] = self._apply_provider_health(model, probe)
        return results
