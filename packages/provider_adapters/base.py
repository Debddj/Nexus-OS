"""Nexus OS — Provider Adapter base interfaces, Pydantic v2 contracts, and exceptions."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


def _utc_now() -> datetime:
    return datetime.now(UTC)


HealthStatusLiteral = Literal["unknown", "online", "degraded", "offline", "unconfigured"]


@dataclass
class ProviderConfig:
    """Legacy Phase 0 provider configuration dataclass."""

    provider: str
    base_url: str | None = None
    api_key_env: str | None = None


class ProviderError(Exception):
    """Base exception raised by model provider adapters and gateway calls."""

    def __init__(self, message: str, *, provider: str = "unknown", status_code: int | None = None) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code


class ProviderUnavailableError(ProviderError):
    """Raised when a provider or all fallback candidates are unreachable or failing."""


class ProviderAuthenticationError(ProviderError):
    """Raised when provider credentials are missing or rejected."""


class ProviderRateLimitError(ProviderError):
    """Raised when a provider returns HTTP 429 or rate-limit exhaustion."""


class ProviderTimeoutError(ProviderError):
    """Raised when a provider request exceeds its configured timeout."""


class ChatMessage(BaseModel):
    """Normalized chat message payload."""

    model_config = ConfigDict(extra="allow")

    role: str = Field(min_length=1)
    content: str | list[dict[str, Any]] | None = ""
    name: str | None = None
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None


class ModelRequest(BaseModel):
    """Unified request contract for model completion and streaming."""

    model_config = ConfigDict(populate_by_name=True, arbitrary_types_allowed=True)

    model: str = Field(default="auto", min_length=1)
    messages: list[ChatMessage | dict[str, Any]] = Field(default_factory=list)
    prompt: str | None = None
    system_prompt: str | None = None
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=1)
    stream: bool = False
    tools: list[dict[str, Any]] | None = None
    tool_choice: str | dict[str, Any] | None = None
    response_format: dict[str, Any] | type[BaseModel] | None = None
    timeout_seconds: float = Field(default=60.0, gt=0.0)
    user: str | None = None
    request_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    def normalized_messages(self) -> list[dict[str, Any]]:
        """Return OpenAI-compatible message dicts from messages or prompt/system_prompt."""
        result: list[dict[str, Any]] = []
        if self.messages:
            for msg in self.messages:
                if isinstance(msg, ChatMessage):
                    result.append(msg.model_dump(exclude_none=True))
                else:
                    result.append(dict(msg))
        elif self.prompt is not None:
            result.append({"role": "user", "content": self.prompt})

        if self.system_prompt:
            has_system = any(m.get("role") == "system" for m in result)
            if not has_system:
                result.insert(0, {"role": "system", "content": self.system_prompt})
        return result

    def serialized_response_format(self) -> dict[str, Any] | None:
        """Convert Pydantic model class or dict response_format into JSON-serializable schema."""
        if self.response_format is None:
            return None
        if isinstance(self.response_format, dict):
            return self.response_format
        if isinstance(self.response_format, type) and issubclass(self.response_format, BaseModel):
            return {
                "type": "json_schema",
                "json_schema": {
                    "name": self.response_format.__name__,
                    "schema": self.response_format.model_json_schema(),
                },
            }
        return None


class ModelResponse(BaseModel):
    """Unified completion response returned by ModelProvider and ModelRouter."""

    model_config = ConfigDict(populate_by_name=True)

    model: str
    provider: str = "litellm"
    content: str = ""
    finish_reason: str | None = "stop"
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0.0)
    latency_ms: float = Field(default=0.0, ge=0.0)
    fallback_used: bool = False
    attempted_models: list[str] = Field(default_factory=list)
    raw: dict[str, Any] = Field(default_factory=dict)


class ModelStreamChunk(BaseModel):
    """Incremental chunk yielded during streaming completions."""

    model_config = ConfigDict(populate_by_name=True)

    model: str
    delta: str = ""
    finish_reason: str | None = None
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    is_final: bool = False
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0.0)
    raw: dict[str, Any] = Field(default_factory=dict)


class ProviderHealth(BaseModel):
    """Real-time provider health probe result."""

    model_config = ConfigDict(populate_by_name=True)

    provider: str
    status: HealthStatusLiteral = "unknown"
    latency_ms: float | None = None
    error: str | None = None
    checked_at: datetime = Field(default_factory=_utc_now)
    available_models: list[str] = Field(default_factory=list)
    rate_limit_remaining: int | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class ProviderCapabilities(BaseModel):
    """Provider capability, pricing, and context-window metadata."""

    model_config = ConfigDict(populate_by_name=True)

    provider: str
    models: list[str] = Field(default_factory=list)
    supports_streaming: bool = True
    supports_vision: bool = False
    supports_structured_output: bool = False
    supports_tool_calling: bool = False
    is_local: bool = False
    verified: bool = False
    pricing: dict[str, dict[str, float]] = Field(default_factory=dict)
    context_windows: dict[str, int] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ModelProvider(ABC):
    """Abstract interface implemented by LiteLLM gateway and provider adapters."""

    provider_name: str = "base"

    @abstractmethod
    async def generate(self, request: ModelRequest) -> ModelResponse:
        """Execute a non-streaming completion request."""
        raise NotImplementedError

    @abstractmethod
    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamChunk]:
        """Execute a streaming completion request yielding ModelStreamChunk items."""
        raise NotImplementedError
        if False:  # pragma: no cover
            yield ModelStreamChunk(model=request.model)

    @abstractmethod
    async def health_check(self) -> ProviderHealth:
        """Perform a real health check without faking online status."""
        raise NotImplementedError

    @abstractmethod
    async def get_capabilities(self) -> ProviderCapabilities:
        """Return verified or cataloged provider capabilities and pricing metadata."""
        raise NotImplementedError
