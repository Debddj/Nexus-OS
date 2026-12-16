"""Nexus OS — Model Registry shared package."""

from dataclasses import dataclass


@dataclass
class ModelEntry:
    id: str
    provider: str
    litellm_model: str
    context_window: int = 128000


class ModelRegistry:
    """Registry for configured cloud and local LLM endpoints."""

    def __init__(self) -> None:
        self._models: dict[str, ModelEntry] = {}

    def register(self, entry: ModelEntry) -> None:
        self._models[entry.id] = entry

    def get(self, model_id: str) -> ModelEntry | None:
        return self._models.get(model_id)

    def list_all(self) -> list[ModelEntry]:
        return list(self._models.values())
