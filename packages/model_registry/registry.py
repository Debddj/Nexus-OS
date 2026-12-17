"""Nexus OS — In-memory Model Registry (Step 2.2)."""

from __future__ import annotations

from collections.abc import Iterable

from packages.model_registry.models import ModelConfig, ModelEntry


class ModelRegistry:
    """Registry for configured and dynamically discovered cloud & local LLMs."""

    def __init__(self) -> None:
        self._models: dict[str, ModelConfig] = {}

    def register(self, entry: ModelConfig | ModelEntry) -> ModelConfig:
        """Register a ModelConfig (or legacy ModelEntry) by model_id."""
        config = entry.to_model_config() if isinstance(entry, ModelEntry) else entry
        self._models[config.model_id] = config
        return config

    def upsert(self, entry: ModelConfig | ModelEntry) -> ModelConfig:
        """Insert or update a model configuration."""
        return self.register(entry)

    def register_many(self, entries: Iterable[ModelConfig | ModelEntry]) -> list[ModelConfig]:
        """Register multiple model entries and return normalized ModelConfig objects."""
        return [self.register(entry) for entry in entries]

    def unregister(self, model_id: str) -> bool:
        """Remove a model from the registry if present."""
        return self._models.pop(model_id, None) is not None

    def get(self, model_id: str) -> ModelConfig | None:
        """Look up a registered model by model_id (or litellm_model fallback)."""
        if model_id in self._models:
            return self._models[model_id]
        for cfg in self._models.values():
            if cfg.litellm_model == model_id:
                return cfg
        return None

    def list_all(self, *, enabled_only: bool = False, provider: str | None = None) -> list[ModelConfig]:
        """Return registered models with optional enabled and provider filtering."""
        items = list(self._models.values())
        if enabled_only:
            items = [m for m in items if m.enabled]
        if provider:
            items = [m for m in items if m.provider == provider]
        return items

    def find_by_capability(
        self,
        capability: str,
        *,
        min_context_window: int = 0,
        enabled_only: bool = True,
    ) -> list[ModelConfig]:
        """Find registered models matching a capability and minimum context window."""
        return [
            m
            for m in self.list_all(enabled_only=enabled_only)
            if m.has_capability(capability) and m.context_window >= min_context_window
        ]

    def update_benchmark_score(self, model_id: str, category: str, score: float) -> ModelConfig | None:
        """Record a benchmark category score (0.0-1.0) on a registered model."""
        model = self.get(model_id)
        if model is None:
            return None
        updated_scores = dict(model.benchmark_scores)
        updated_scores[category] = max(0.0, min(1.0, float(score)))
        updated = model.model_copy(update={"benchmark_scores": updated_scores})
        self._models[updated.model_id] = updated
        return updated

    def clear(self) -> None:
        """Remove all registered models."""
        self._models.clear()
