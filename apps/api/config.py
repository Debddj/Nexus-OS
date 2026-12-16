"""
Nexus OS — Configuration (pydantic-settings)
"""

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    # App
    NEXUS_ENV: str = "development"
    NEXUS_SECRET_KEY: str = "change-this-to-a-random-secret-key"
    NEXUS_API_PORT: int = 8000

    # PostgreSQL
    DATABASE_URL: str = "postgresql+asyncpg://nexus:nexus_dev_password@localhost:5432/nexus_os"

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"

    # Neo4j
    NEO4J_URI: str = "bolt://localhost:7687"
    NEO4J_USER: str = "neo4j"
    NEO4J_PASSWORD: str = "nexus_neo4j_dev"

    # Qdrant
    QDRANT_URL: str = "http://localhost:6333"

    # RabbitMQ / Celery
    CELERY_BROKER_URL: str = "amqp://nexus:nexus_rabbit_dev@localhost:5672//"

    # LiteLLM
    LITELLM_BASE_URL: str = "http://localhost:4000"
    LITELLM_MASTER_KEY: str = "sk-nexus-litellm-master"

    # Ollama
    OLLAMA_HOST: str = "http://localhost:11434"

    # AI Provider Keys (optional — can also be set in LiteLLM config)
    OPENAI_API_KEY: str = ""
    ANTHROPIC_API_KEY: str = ""

    model_config = {"env_file": "../../.env", "extra": "ignore"}


settings = Settings()
