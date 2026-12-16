"""Nexus OS — Provider Adapters shared package."""

from dataclasses import dataclass


@dataclass
class ProviderConfig:
    provider: str
    base_url: str | None = None
    api_key_env: str | None = None
