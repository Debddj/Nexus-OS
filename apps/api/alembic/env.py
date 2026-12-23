"""Alembic async environment configuration for Nexus OS."""

from __future__ import annotations

import asyncio
import os
import sys
from logging.config import fileConfig
from pathlib import Path

from sqlalchemy import inspect, pool, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context

API_DIR = Path(__file__).resolve().parents[1]
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import database.models  # noqa: F401
from config import settings
from database import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


_DEFAULT_INI_URL = "postgresql+asyncpg://nexus:nexus_dev_password@localhost:5432/nexus_os"
_LEGACY_REVISION_IDS = {
    "0003_phase3_tools_and_permissions": "0003_phase3_tools_permissions",
}


def get_database_url() -> str:
    """Resolve database URL from env var, programmatic Alembic override, or app settings."""
    env_url = os.getenv("DATABASE_URL")
    if env_url:
        return env_url
    configured_url = config.get_main_option("sqlalchemy.url")
    if configured_url and configured_url not in (
        "",
        "driver://user:pass@localhost/dbname",
        _DEFAULT_INI_URL,
    ):
        return configured_url
    return settings.DATABASE_URL


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = get_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=url.startswith("sqlite"),
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def _normalize_legacy_revision_ids(connection: Connection) -> None:
    """Rewrite revision IDs that exceeded Alembic's VARCHAR(32) version column."""
    if not inspect(connection).has_table("alembic_version"):
        return
    for legacy_id, current_id in _LEGACY_REVISION_IDS.items():
        connection.execute(
            text(
                "UPDATE alembic_version SET version_num = :current_id "
                "WHERE version_num = :legacy_id"
            ),
            {"current_id": current_id, "legacy_id": legacy_id},
        )


def do_run_migrations(connection: Connection) -> None:
    """Execute migrations using an active synchronous connection."""
    is_sqlite = connection.dialect.name == "sqlite"
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=is_sqlite,
        compare_type=True,
    )

    with context.begin_transaction():
        _normalize_legacy_revision_ids(connection)
        context.run_migrations()


async def run_async_migrations() -> None:
    """Run migrations in 'online' mode using an async SQLAlchemy engine."""
    url = get_database_url()
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = url

    connectable = async_engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Entrypoint for online Alembic migrations."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
