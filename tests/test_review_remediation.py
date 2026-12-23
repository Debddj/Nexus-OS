"""Regression tests for verified full-stack review findings."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
import yaml
from config import Settings
from pydantic import ValidationError
from schemas.chat import ChatRequest

ROOT = Path(__file__).resolve().parent.parent


def _strong_production_settings() -> dict[str, str]:
    return {
        "NEXUS_ENV": "production",
        "NEXUS_SECRET_KEY": "7f5d8c4b2a914e60b3d1f8c7a6e2d9b0c4f1a8e7d6b3c2f9",
        "NEXUS_ADMIN_PASSWORD": "Correct-Horse-Battery-Staple-42",
        "DATABASE_URL": "postgresql+asyncpg://nexus:StrongDbPassword_42@db:5432/nexus_os",
        "LITELLM_MASTER_KEY": "sk-prod-1234567890abcdef",
        "NEO4J_PASSWORD": "StrongNeo4jPassword_42",
    }


def test_chat_request_rejects_whitespace_only_and_strips_message() -> None:
    with pytest.raises(ValidationError):
        ChatRequest(message=" \n\t ")

    request = ChatRequest(message="  hello nexus  ")
    assert request.message == "hello nexus"


def test_settings_allow_development_defaults() -> None:
    settings = Settings(_env_file=None, NEXUS_ENV="development")
    assert settings.NEXUS_ENV == "development"


def test_settings_reject_weak_defaults_outside_development() -> None:
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            _env_file=None,
            NEXUS_ENV="production",
            NEXUS_SECRET_KEY="change-this-to-a-random-secret-key",
            NEXUS_ADMIN_PASSWORD="nexus-dev-password",
            DATABASE_URL="postgresql+asyncpg://nexus:nexus_dev_password@localhost:5432/nexus_os",
            LITELLM_MASTER_KEY="sk-nexus-litellm-master",
            NEO4J_PASSWORD="nexus_neo4j_dev",
        )

    message = str(exc_info.value)
    for variable in (
        "NEXUS_SECRET_KEY",
        "NEXUS_ADMIN_PASSWORD",
        "DATABASE_URL",
        "LITELLM_MASTER_KEY",
        "NEO4J_PASSWORD",
    ):
        assert variable in message


def test_settings_accept_strong_production_secrets() -> None:
    settings = Settings(_env_file=None, **_strong_production_settings())
    assert settings.NEXUS_ENV == "production"


def test_settings_origin_allowlist_accepts_localhost_custom_origins_and_case() -> None:
    settings = Settings(
        _env_file=None,
        NEXUS_ENV="development",
        NEXUS_ALLOWED_ORIGINS="https://app.example.com/, https://Admin.Example.com",
    )
    assert settings.is_allowed_origin("http://localhost:3000")
    assert settings.is_allowed_origin("http://127.0.0.1:3000/")
    assert settings.is_allowed_origin("https://app.example.com")
    assert settings.is_allowed_origin("https://admin.example.com")
    assert not settings.is_allowed_origin("https://attacker.example")
    assert not settings.is_allowed_origin("null")


def test_settings_allow_production_password_hash_instead_of_plaintext_admin_password() -> None:
    values = _strong_production_settings()
    values["NEXUS_ADMIN_PASSWORD"] = "nexus-dev-password"
    values["NEXUS_ADMIN_PASSWORD_HASH"] = "$argon2id$v=19$m=65536,t=3,p=4$hash"
    settings = Settings(_env_file=None, **values)
    assert settings.NEXUS_ADMIN_PASSWORD_HASH.startswith("$argon2id$")


def test_compose_initializes_schema_and_uses_python_litellm_healthcheck() -> None:
    for compose_name in ("docker-compose.yml", "docker-compose.prod.yml"):
        compose = yaml.safe_load(
            (ROOT / "infrastructure" / "docker" / compose_name).read_text(encoding="utf-8")
        )
        postgres = compose["services"]["postgres"]
        volumes = postgres["volumes"]
        assert any(
            volume.startswith("../database/schema.sql:/docker-entrypoint-initdb.d/")
            for volume in volumes
        ), f"{compose_name} must initialize a fresh volume from schema.sql"

        litellm = compose["services"]["litellm"]
        command = " ".join(str(part) for part in litellm["command"])
        assert "--detailed_debug" not in command
        healthcheck = " ".join(str(part) for part in litellm["healthcheck"]["test"])
        assert "urllib.request" in healthcheck
        assert "/health/liveliness" in healthcheck
        assert "curl" not in healthcheck


def test_api_pyproject_declares_explicit_packaging() -> None:
    with (ROOT / "apps" / "api" / "pyproject.toml").open("rb") as handle:
        data = tomllib.load(handle)

    assert data["build-system"]["build-backend"] == "setuptools.build_meta"
    setuptools_config = data["tool"]["setuptools"]
    assert {"config", "main"} <= set(setuptools_config["py-modules"])
    package_find = setuptools_config["packages"]["find"]
    assert package_find["where"] == ["."]
    assert {"auth*", "database*", "routers*", "schemas*", "services*"} <= set(
        package_find["include"]
    )


def test_workspace_uses_single_pnpm_lockfile() -> None:
    assert (ROOT / "pnpm-lock.yaml").is_file()
    assert not (ROOT / "apps" / "web" / "package-lock.json").exists()


def test_brain_scene_has_no_render_time_randomness() -> None:
    source = (ROOT / "apps" / "web" / "components" / "brain" / "brain-scene.tsx").read_text(
        encoding="utf-8"
    )
    assert "Math.random" not in source


def test_practical_docs_match_provisioned_infrastructure() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    development = (ROOT / "docs" / "phase-0" / "development-environment.md").read_text(
        encoding="utf-8"
    )
    for stale in ("Neo4j", "Qdrant", "RabbitMQ"):
        assert stale not in readme
        assert stale not in development


def test_env_example_avoids_old_default_credentials() -> None:
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    for stale in (
        "nexus_dev_password",
        "nexus_neo4j_dev",
        "sk-nexus-litellm-master",
        "sk-your-openai-key",
        "sk-ant-your-anthropic-key",
    ):
        assert stale not in example
