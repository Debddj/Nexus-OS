"""Nexus OS — Dynamic Model Discovery Service (Step 2.2)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import httpx
import yaml

from packages.model_registry.models import ModelConfig
from packages.model_registry.registry import ModelRegistry
from packages.provider_adapters.providers import PROVIDER_MODEL_CATALOG


def _default_config_path() -> Path:
    return Path(__file__).resolve().parents[2] / "infrastructure" / "litellm" / "config.yaml"


def _infer_provider(litellm_model: str) -> str:
    if "/" in litellm_model:
        prefix = litellm_model.split("/", 1)[0].strip().lower()
        if prefix in ("openai", "anthropic", "ollama"):
            return prefix
        return prefix
    lowered = litellm_model.lower()
    if lowered.startswith(("gpt-", "o1", "o3", "o4", "codex")):
        return "openai"
    if lowered.startswith("claude"):
        return "anthropic"
    return "ollama"


def _build_config_from_catalog(
    *,
    model_id: str,
    provider: str,
    litellm_model: str,
    api_base: str | None = None,
    metadata_verified: bool = False,
    overrides: dict[str, Any] | None = None,
) -> ModelConfig:
    provider_catalog = PROVIDER_MODEL_CATALOG.get(provider, {})
    model_name = litellm_model.split("/", 1)[-1] if "/" in litellm_model else litellm_model

    catalog_info = provider_catalog.get(model_id)
    if catalog_info is None:
        base_name = model_id.split(":", 1)[0]
        catalog_info = provider_catalog.get(base_name)
    if catalog_info is None:
        for entry in provider_catalog.values():
            if entry.get("model_name") == model_name or entry.get("litellm_model") == litellm_model:
                catalog_info = entry
                break

    data: dict[str, Any] = {
        "model_id": model_id,
        "provider": provider,
        "model_name": model_name,
        "litellm_model": litellm_model,
        "capabilities": ["chat", "coding"] if provider == "ollama" else ["chat"],
        "context_window": 32768 if provider == "ollama" else 128000,
        "supports_streaming": True,
        "supports_vision": False,
        "supports_structured_output": provider != "ollama",
        "is_local": provider == "ollama",
        "enabled": True,
        "cost_per_1k_input": 0.0,
        "cost_per_1k_output": 0.0,
        "metadata_verified": metadata_verified,
        "api_base": api_base,
    }
    if catalog_info:
        data.update(
            {
                "model_name": catalog_info.get("model_name", model_name),
                "litellm_model": catalog_info.get("litellm_model", litellm_model),
                "capabilities": list(catalog_info.get("capabilities", data["capabilities"])),
                "context_window": int(catalog_info.get("context_window", data["context_window"])),
                "supports_streaming": bool(catalog_info.get("supports_streaming", True)),
                "supports_vision": bool(catalog_info.get("supports_vision", False)),
                "supports_structured_output": bool(catalog_info.get("supports_structured_output", False)),
                "is_local": bool(catalog_info.get("is_local", provider == "ollama")),
                "cost_per_1k_input": float(catalog_info.get("cost_per_1k_input", 0.0)),
                "cost_per_1k_output": float(catalog_info.get("cost_per_1k_output", 0.0)),
            }
        )
    if overrides:
        data.update({k: v for k, v in overrides.items() if v is not None})
    return ModelConfig(**data)


class ModelDiscoveryService:
    """Discovers models from LiteLLM config.yaml, LiteLLM /model/info, and Ollama /api/tags."""

    def __init__(
        self,
        *,
        config_path: str | Path | None = None,
        litellm_base_url: str | None = None,
        litellm_api_key: str | None = None,
        ollama_base_url: str | None = None,
        http_client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 3.0,
    ) -> None:
        self.config_path = Path(config_path) if config_path else _default_config_path()
        self.litellm_base_url = (litellm_base_url or os.getenv("LITELLM_BASE_URL") or "http://localhost:4000").rstrip("/")
        self.litellm_api_key = litellm_api_key if litellm_api_key is not None else os.getenv("LITELLM_MASTER_KEY", "")
        self.ollama_base_url = (
            ollama_base_url or os.getenv("OLLAMA_HOST") or os.getenv("OLLAMA_API_BASE") or "http://localhost:11434"
        ).rstrip("/")
        self._http_client = http_client
        self.timeout_seconds = timeout_seconds

    def discover_from_yaml(self, config_path: str | Path | None = None) -> list[ModelConfig]:
        """Load configured models from infrastructure/litellm/config.yaml."""
        path = Path(config_path) if config_path else self.config_path
        if not path.is_file():
            return []
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        entries = raw.get("model_list") or []
        discovered: list[ModelConfig] = []

        for entry in entries:
            if not isinstance(entry, dict):
                continue
            model_id = entry.get("model_name")
            params = entry.get("litellm_params") or {}
            litellm_model = params.get("model")
            if not isinstance(model_id, str) or not isinstance(litellm_model, str):
                continue
            provider = _infer_provider(litellm_model)
            api_base = params.get("api_base")
            if isinstance(api_base, str) and api_base.startswith("os.environ/"):
                env_name = api_base.split("/", 1)[1]
                api_base = os.getenv(env_name) or self.ollama_base_url

            model_info = entry.get("model_info") or {}
            overrides: dict[str, Any] = {}
            if isinstance(model_info, dict):
                if "max_tokens" in model_info:
                    overrides["context_window"] = model_info["max_tokens"]
                if "input_cost_per_token" in model_info:
                    overrides["cost_per_1k_input"] = float(model_info["input_cost_per_token"]) * 1000.0
                if "output_cost_per_token" in model_info:
                    overrides["cost_per_1k_output"] = float(model_info["output_cost_per_token"]) * 1000.0

            discovered.append(
                _build_config_from_catalog(
                    model_id=model_id,
                    provider=provider,
                    litellm_model=litellm_model,
                    api_base=api_base if isinstance(api_base, str) else None,
                    metadata_verified=False,
                    overrides=overrides,
                )
            )
        return discovered

    def load_fallback_groups(self, config_path: str | Path | None = None) -> dict[str, list[str]]:
        """Extract router_settings.fallbacks mapping from LiteLLM config.yaml."""
        path = Path(config_path) if config_path else self.config_path
        if not path.is_file():
            return {}
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        router_settings = raw.get("router_settings") or {}
        fallbacks: dict[str, list[str]] = {}
        for item in router_settings.get("fallbacks") or []:
            if isinstance(item, dict):
                for primary, targets in item.items():
                    if isinstance(primary, str) and isinstance(targets, list):
                        fallbacks[primary] = [str(t) for t in targets]
        return fallbacks

    async def _http_get(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
        if self._http_client is not None:
            return await self._http_client.get(url, headers=headers or {}, timeout=self.timeout_seconds)
        async with httpx.AsyncClient() as client:
            return await client.get(url, headers=headers or {}, timeout=self.timeout_seconds)

    async def discover_from_litellm_proxy(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
    ) -> list[ModelConfig]:
        """Query LiteLLM proxy /model/info to discover live registered models."""
        target_url = (base_url or self.litellm_base_url).rstrip("/")
        token = api_key if api_key is not None else self.litellm_api_key
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        try:
            resp = await self._http_get(f"{target_url}/model/info", headers=headers)
            if resp.status_code != 200:
                return []
            payload = resp.json()
        except (httpx.HTTPError, ValueError):
            return []

        items = payload.get("data") if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            return []

        discovered: list[ModelConfig] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            model_id = item.get("model_name")
            params = item.get("litellm_params") or {}
            info = item.get("model_info") or {}
            litellm_model = params.get("model") or info.get("key") or model_id
            if not isinstance(model_id, str) or not isinstance(litellm_model, str):
                continue
            provider = _infer_provider(litellm_model)
            overrides: dict[str, Any] = {}
            if isinstance(info, dict):
                ctx = info.get("max_input_tokens") or info.get("max_tokens")
                if isinstance(ctx, int) and ctx > 0:
                    overrides["context_window"] = ctx
                if info.get("input_cost_per_token") is not None:
                    overrides["cost_per_1k_input"] = float(info["input_cost_per_token"]) * 1000.0
                if info.get("output_cost_per_token") is not None:
                    overrides["cost_per_1k_output"] = float(info["output_cost_per_token"]) * 1000.0
                if info.get("supports_vision") is not None:
                    overrides["supports_vision"] = bool(info["supports_vision"])
                if info.get("supports_response_schema") is not None:
                    overrides["supports_structured_output"] = bool(info["supports_response_schema"])

            discovered.append(
                _build_config_from_catalog(
                    model_id=model_id,
                    provider=provider,
                    litellm_model=litellm_model,
                    api_base=params.get("api_base") if isinstance(params.get("api_base"), str) else None,
                    metadata_verified=True,
                    overrides=overrides,
                )
            )
        return discovered

    async def discover_from_ollama(self, *, base_url: str | None = None) -> list[ModelConfig]:
        """Query Ollama /api/tags to discover locally pulled models."""
        target_url = (base_url or self.ollama_base_url).rstrip("/")
        try:
            resp = await self._http_get(f"{target_url}/api/tags")
            if resp.status_code != 200:
                return []
            payload = resp.json()
        except (httpx.HTTPError, ValueError):
            return []

        raw_models = payload.get("models") if isinstance(payload, dict) else []
        if not isinstance(raw_models, list):
            return []

        discovered: list[ModelConfig] = []
        for item in raw_models:
            if not isinstance(item, dict):
                continue
            name = item.get("name") or item.get("model")
            if not isinstance(name, str) or not name:
                continue
            model_id = name.removesuffix(":latest")
            discovered.append(
                _build_config_from_catalog(
                    model_id=model_id,
                    provider="ollama",
                    litellm_model=f"ollama/{name}",
                    api_base=target_url,
                    metadata_verified=True,
                    overrides={"model_name": name, "is_local": True},
                )
            )
        return discovered

    async def discover_all(
        self,
        registry: ModelRegistry | None = None,
        *,
        config_path: str | Path | None = None,
        litellm_base_url: str | None = None,
        litellm_api_key: str | None = None,
        ollama_base_url: str | None = None,
    ) -> list[ModelConfig]:
        """Discover models from YAML config, LiteLLM proxy, and Ollama, merging by model_id."""
        merged: dict[str, ModelConfig] = {}

        for cfg in self.discover_from_yaml(config_path):
            merged[cfg.model_id] = cfg

        for cfg in await self.discover_from_litellm_proxy(
            base_url=litellm_base_url,
            api_key=litellm_api_key,
        ):
            existing = merged.get(cfg.model_id)
            if existing is not None:
                # Preserve richer catalog fields when proxy omits them, mark verified
                merged[cfg.model_id] = existing.model_copy(
                    update={
                        "metadata_verified": True,
                        "litellm_model": cfg.litellm_model or existing.litellm_model,
                        "context_window": cfg.context_window or existing.context_window,
                    }
                )
            else:
                merged[cfg.model_id] = cfg

        for cfg in await self.discover_from_ollama(base_url=ollama_base_url):
            existing = merged.get(cfg.model_id)
            if existing is not None:
                merged[cfg.model_id] = existing.model_copy(
                    update={
                        "metadata_verified": True,
                        "is_local": True,
                        "api_base": cfg.api_base or existing.api_base,
                    }
                )
            else:
                merged[cfg.model_id] = cfg

        results = list(merged.values())
        if registry is not None:
            registry.register_many(results)
        return results
