"""Nexus OS — Structured Model Configuration and Health State models (Steps 2.2 & 2.4)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

HealthStatus = Literal["unknown", "online", "degraded", "offline", "unconfigured"]

_CAPABILITY_ALIASES: dict[str, str] = {
    "code": "coding",
    "tools": "tool_calling",
    "structured_outputs": "structured_output",
    "json": "structured_output",
}


def normalize_capability(capability: str) -> str:
    """Normalize capability aliases to canonical capability names."""
    key = capability.strip().lower()
    return _CAPABILITY_ALIASES.get(key, key)


@dataclass
class ModelEntry:
    """Legacy Phase 0 model entry kept for backward compatibility."""

    id: str
    provider: str
    litellm_model: str
    context_window: int = 128000

    def to_model_config(self) -> ModelConfig:
        model_name = self.litellm_model.split("/", 1)[-1] if "/" in self.litellm_model else self.litellm_model
        return ModelConfig(
            model_id=self.id,
            provider=self.provider,
            model_name=model_name,
            litellm_model=self.litellm_model,
            context_window=self.context_window,
            is_local=(self.provider == "ollama"),
        )


class ModelConfig(BaseModel):
    """Structured Pydantic v2 model metadata and pricing configuration."""

    model_config = ConfigDict(populate_by_name=True)

    model_id: str = Field(min_length=1)
    provider: str = Field(min_length=1)
    model_name: str = Field(min_length=1)
    display_name: str | None = None
    capabilities: list[str] = Field(default_factory=list)
    context_window: int = Field(default=128000, gt=0)
    supports_streaming: bool = True
    supports_vision: bool = False
    supports_structured_output: bool = False
    is_local: bool = False
    enabled: bool = True
    cost_per_1k_input: float = Field(default=0.0, ge=0.0)
    cost_per_1k_output: float = Field(default=0.0, ge=0.0)
    metadata_verified: bool = False
    litellm_model: str = ""
    avg_latency_ms: float | None = Field(default=None, ge=0.0)
    reliability_score: float = Field(default=0.95, ge=0.0, le=1.0)
    benchmark_scores: dict[str, float] = Field(default_factory=dict)
    api_base: str | None = None
    tags: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _normalize_fields(self) -> ModelConfig:
        normalized_caps: list[str] = []
        for cap in self.capabilities:
            norm = normalize_capability(cap)
            if norm and norm not in normalized_caps:
                normalized_caps.append(norm)
        if self.supports_vision and "vision" not in normalized_caps:
            normalized_caps.append("vision")
        if self.supports_structured_output and "structured_output" not in normalized_caps:
            normalized_caps.append("structured_output")
        self.capabilities = normalized_caps

        if "vision" in normalized_caps:
            self.supports_vision = True
        if "structured_output" in normalized_caps:
            self.supports_structured_output = True
        if self.provider == "ollama":
            self.is_local = True
        if not self.display_name:
            self.display_name = self.model_id
        if not self.litellm_model:
            self.litellm_model = f"{self.provider}/{self.model_name}"
        return self

    def has_capability(self, capability: str) -> bool:
        """Check whether the model supports a capability (handling common aliases)."""
        norm = normalize_capability(capability)
        if norm == "vision":
            return self.supports_vision or "vision" in self.capabilities
        if norm == "structured_output":
            return self.supports_structured_output or "structured_output" in self.capabilities
        if norm == "streaming":
            return self.supports_streaming or "streaming" in self.capabilities
        return norm in self.capabilities


class ModelHealthState(BaseModel):
    """Live runtime health and cooldown state for a model (starts 'unknown')."""

    model_config = ConfigDict(populate_by_name=True)

    model_id: str
    status: HealthStatus = "unknown"
    latency_ms: float | None = None
    error_count: int = Field(default=0, ge=0)
    consecutive_failures: int = Field(default=0, ge=0)
    rate_limit_remaining: int | None = None
    last_checked_at: datetime | None = None
    cooldown_until: datetime | None = None
    last_error: str | None = None
