"""
Nexus OS — Configuration (pydantic-settings)
"""

from pathlib import Path
from urllib.parse import unquote, urlsplit

from pydantic import model_validator
from pydantic_settings import BaseSettings

_ROOT_DIR = Path(__file__).resolve().parents[2]
_ROOT_ENV_FILE = str(_ROOT_DIR / ".env")
_DEFAULT_LITELLM_CONFIG_PATH = str(_ROOT_DIR / "infrastructure" / "litellm" / "config.yaml")

_NON_PRODUCTION_ENVS = frozenset({"development", "dev", "test", "testing", "ci", "local"})
_WEAK_SECRET_MARKERS = (
    "change-this",
    "change-me",
    "dev-only",
    "replace-with",
    "nexus_dev_password",
    "nexus-dev-password",
    "nexus_neo4j_dev",
    "sk-nexus-litellm-master",
    "sk-your-",
    "your-openai-key",
    "your-anthropic-key",
    "your-nvidia-key",
    "your-gemini-api-key",
)


def _is_weak_secret(value: str, *, min_length: int) -> bool:
    candidate = value.strip()
    if len(candidate) < min_length:
        return True
    lowered = candidate.lower()
    return any(marker in lowered for marker in _WEAK_SECRET_MARKERS)


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    # App
    NEXUS_ENV: str = "development"
    NEXUS_SECRET_KEY: str = "change-this-to-a-random-secret-key"
    NEXUS_ALLOWED_ORIGINS: str = ""
    NEXUS_API_PORT: int = 8000
    NEXUS_WEB_PORT: int = 3000

    # Auth & Sessions (Single-User Admin Model)
    SESSION_COOKIE_NAME: str = "nexus_session"
    SESSION_TTL_HOURS: int = 168
    SESSION_COOKIE_SECURE: bool = False
    NEXUS_ADMIN_EMAIL: str = "admin@nexus.local"
    NEXUS_ADMIN_PASSWORD: str = "nexus-dev-password"
    NEXUS_ADMIN_PASSWORD_HASH: str = ""

    # PostgreSQL & Pool
    DATABASE_URL: str = "postgresql+asyncpg://nexus:nexus_dev_password@localhost:5432/nexus_os"
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_ECHO: bool = False

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"

    # Neo4j (optional; not provisioned by the default Compose stack)
    NEO4J_URI: str = "bolt://localhost:7687"
    NEO4J_USER: str = "neo4j"
    NEO4J_PASSWORD: str = ""

    # Qdrant
    QDRANT_URL: str = "http://localhost:6333"

    # Celery broker (Redis is the default broker; RabbitMQ is not provisioned)
    CELERY_BROKER_URL: str = "redis://localhost:6379/0"

    # LiteLLM & Model Routing (Phase 2)
    LITELLM_BASE_URL: str = "http://localhost:4000"
    LITELLM_MASTER_KEY: str = "sk-nexus-litellm-master"
    LITELLM_CONFIG_PATH: str = _DEFAULT_LITELLM_CONFIG_PATH
    MODEL_HEALTH_CHECK_INTERVAL_SECONDS: int = 60
    DEFAULT_GLOBAL_DAILY_BUDGET_USD: float = 25.0
    DEFAULT_REQUEST_MAX_COST_USD: float = 1.0

    # Ollama
    OLLAMA_HOST: str = "http://localhost:11434"

    # AI Provider Keys (optional — can also be set in LiteLLM config)
    OPENAI_API_KEY: str = ""
    ANTHROPIC_API_KEY: str = ""

    # Phase 3: Sandbox, Workspaces & Browser Tools
    NEXUS_WORKSPACES_ROOT: str = str(_ROOT_DIR / "workspaces" / "projects")
    SANDBOX_DEFAULT_IMAGE: str = "python:3.11-slim"
    SANDBOX_DEFAULT_TIMEOUT_SECONDS: int = 30
    SANDBOX_MEMORY_LIMIT_MB: int = 512
    SANDBOX_CPU_LIMIT: float = 1.0
    SANDBOX_PIDS_LIMIT: int = 128
    SANDBOX_NETWORK_ENABLED: bool = False
    SANDBOX_IDLE_TTL_SECONDS: int = 1800
    BROWSER_MAX_DOWNLOAD_BYTES: int = 26_214_400

    model_config = {"env_file": _ROOT_ENV_FILE, "extra": "ignore"}

    @property
    def allowed_origins(self) -> list[str]:
        """Return the browser origins allowed for CORS and WebSocket handshakes."""
        origins = [
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            f"http://localhost:{self.NEXUS_WEB_PORT}",
            f"http://127.0.0.1:{self.NEXUS_WEB_PORT}",
        ]
        origins.extend(
            candidate.strip().rstrip("/")
            for candidate in self.NEXUS_ALLOWED_ORIGINS.split(",")
            if candidate.strip()
        )
        return list(dict.fromkeys(origins))

    def is_allowed_origin(self, origin: str) -> bool:
        """Check an Origin header against the normalized allowlist."""
        normalized = origin.strip().rstrip("/").lower()
        return any(normalized == allowed.lower() for allowed in self.allowed_origins)

    @model_validator(mode="after")
    def _validate_security_outside_development(self) -> "Settings":
        """Reject default or weak credentials before starting a non-development app."""
        if self.NEXUS_ENV.strip().lower() in _NON_PRODUCTION_ENVS:
            return self

        issues: list[str] = []
        if _is_weak_secret(self.NEXUS_SECRET_KEY, min_length=32):
            issues.append(
                "NEXUS_SECRET_KEY must be a non-default random secret of at least 32 characters"
            )
        if not self.NEXUS_ADMIN_PASSWORD_HASH.strip() and _is_weak_secret(
            self.NEXUS_ADMIN_PASSWORD, min_length=12
        ):
            issues.append(
                "NEXUS_ADMIN_PASSWORD must be at least 12 characters or set NEXUS_ADMIN_PASSWORD_HASH"
            )
        if _is_weak_secret(self.LITELLM_MASTER_KEY, min_length=16):
            issues.append("LITELLM_MASTER_KEY must be a strong non-default value")
        database_url = self.DATABASE_URL.strip()
        parsed_database = urlsplit(database_url)
        database_password = unquote(parsed_database.password or "")
        if not database_url or _is_weak_secret(database_url, min_length=1):
            issues.append("DATABASE_URL must not use a default or placeholder credential")
        elif parsed_database.scheme.lower().startswith("postgres") and (
            not database_password or _is_weak_secret(database_password, min_length=12)
        ):
            issues.append("DATABASE_URL must include a strong non-default database password")
        if self.NEO4J_PASSWORD.strip() and _is_weak_secret(self.NEO4J_PASSWORD, min_length=12):
            issues.append("NEO4J_PASSWORD must be a strong non-default value when configured")
        if issues:
            raise ValueError(
                "Insecure configuration for non-development environment: " + "; ".join(issues)
            )
        return self


settings = Settings()
