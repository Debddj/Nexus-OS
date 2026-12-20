"""
Nexus OS — Configuration (pydantic-settings)
"""

from pathlib import Path

from pydantic_settings import BaseSettings

_ROOT_DIR = Path(__file__).resolve().parents[2]
_ROOT_ENV_FILE = str(_ROOT_DIR / ".env")
_DEFAULT_LITELLM_CONFIG_PATH = str(_ROOT_DIR / "infrastructure" / "litellm" / "config.yaml")


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    # App
    NEXUS_ENV: str = "development"
    NEXUS_SECRET_KEY: str = "change-this-to-a-random-secret-key"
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

    # Neo4j
    NEO4J_URI: str = "bolt://localhost:7687"
    NEO4J_USER: str = "neo4j"
    NEO4J_PASSWORD: str = "nexus_neo4j_dev"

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


settings = Settings()
