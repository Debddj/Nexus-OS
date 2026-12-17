"""Nexus OS — Provider Adapters shared package."""

from packages.provider_adapters.base import (
    ChatMessage,
    HealthStatusLiteral,
    ModelProvider,
    ModelRequest,
    ModelResponse,
    ModelStreamChunk,
    ProviderAuthenticationError,
    ProviderCapabilities,
    ProviderConfig,
    ProviderError,
    ProviderHealth,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from packages.provider_adapters.litellm_gateway import LiteLLMGatewayAdapter
from packages.provider_adapters.providers import (
    PROVIDER_MODEL_CATALOG,
    AnthropicAdapter,
    OllamaAdapter,
    OpenAIAdapter,
)

__all__ = [
    "PROVIDER_MODEL_CATALOG",
    "AnthropicAdapter",
    "ChatMessage",
    "HealthStatusLiteral",
    "LiteLLMGatewayAdapter",
    "ModelProvider",
    "ModelRequest",
    "ModelResponse",
    "ModelStreamChunk",
    "OllamaAdapter",
    "OpenAIAdapter",
    "ProviderAuthenticationError",
    "ProviderCapabilities",
    "ProviderConfig",
    "ProviderError",
    "ProviderHealth",
    "ProviderRateLimitError",
    "ProviderTimeoutError",
    "ProviderUnavailableError",
]
