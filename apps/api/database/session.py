"""Database connection and async session management for Nexus OS API."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

try:
    from config import settings
except ImportError:  # pragma: no cover
    from apps.api.config import settings

from .models import Base


def get_db_url() -> str:
    """Return the configured async database URL."""
    return settings.DATABASE_URL


def _enable_sqlite_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
    """Enable SQLite foreign key enforcement per connection."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


class DatabaseManager:
    """Lifecycle-managed SQLAlchemy 2.x async engine and session manager."""

    def __init__(
        self,
        database_url: str | None = None,
        pool_size: int | None = None,
        max_overflow: int | None = None,
        echo: bool | None = None,
    ) -> None:
        self.database_url: str = database_url or settings.DATABASE_URL
        self.pool_size: int = settings.DB_POOL_SIZE if pool_size is None else pool_size
        self.max_overflow: int = (
            settings.DB_MAX_OVERFLOW if max_overflow is None else max_overflow
        )
        self.echo: bool = settings.DB_ECHO if echo is None else echo

        self._engine: AsyncEngine | None = None
        self._session_factory: async_sessionmaker[AsyncSession] | None = None

    @property
    def is_sqlite(self) -> bool:
        """Return True when the configured database URL uses SQLite."""
        return self.database_url.startswith("sqlite")

    @property
    def engine(self) -> AsyncEngine | None:
        """Return the active AsyncEngine, or None if not started."""
        return self._engine

    @property
    def session_factory(self) -> async_sessionmaker[AsyncSession] | None:
        """Return the active async_sessionmaker, or None if not started."""
        return self._session_factory

    @property
    def is_initialized(self) -> bool:
        """Return True if the engine and session factory are initialized."""
        return self._engine is not None and self._session_factory is not None

    def engine_options(self) -> dict[str, Any]:
        """Build SQLAlchemy create_async_engine keyword arguments for the dialect."""
        kwargs: dict[str, Any] = {
            "echo": self.echo,
            "pool_pre_ping": True,
        }
        if self.is_sqlite:
            kwargs["connect_args"] = {"check_same_thread": False}
            if ":memory:" in self.database_url or "mode=memory" in self.database_url:
                kwargs["poolclass"] = StaticPool
        else:
            kwargs["pool_size"] = self.pool_size
            kwargs["max_overflow"] = self.max_overflow
        return kwargs

    async def startup(self) -> AsyncEngine:
        """Initialize the shared async engine and session factory once."""
        if self._engine is not None and self._session_factory is not None:
            return self._engine

        engine = create_async_engine(self.database_url, **self.engine_options())
        if self.is_sqlite:
            event.listen(engine.sync_engine, "connect", _enable_sqlite_foreign_keys)

        self._engine = engine
        self._session_factory = async_sessionmaker(
            bind=engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
        return engine

    async def shutdown(self) -> None:
        """Dispose the shared engine and close pooled connections."""
        if self._engine is not None:
            await self._engine.dispose()
        self._engine = None
        self._session_factory = None

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """Provide an async transactional session with auto-commit and rollback."""
        if self._session_factory is None:
            await self.startup()
        assert self._session_factory is not None

        async with self._session_factory() as db_session:
            try:
                yield db_session
                await db_session.commit()
            except Exception:
                await db_session.rollback()
                raise

    async def get_db(self) -> AsyncIterator[AsyncSession]:
        """FastAPI dependency yielding a transactional AsyncSession."""
        async with self.session() as db_session:
            yield db_session

    async def health_check(self) -> bool:
        """Verify database connectivity by executing SELECT 1."""
        if self._engine is None:
            return False
        try:
            async with self._engine.connect() as conn:
                result = await conn.execute(text("SELECT 1"))
                return result.scalar_one() == 1
        except (SQLAlchemyError, OSError, TimeoutError):
            return False

    async def create_all_tables(self) -> None:
        """Create all ORM tables on the managed engine (useful for tests/dev)."""
        if self._engine is None:
            await self.startup()
        assert self._engine is not None
        async with self._engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    async def drop_all_tables(self) -> None:
        """Drop all ORM tables on the managed engine."""
        if self._engine is None:
            await self.startup()
        assert self._engine is not None
        async with self._engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)


db_manager = DatabaseManager()


async def get_db() -> AsyncIterator[AsyncSession]:
    """Module-level FastAPI dependency yielding a transactional AsyncSession."""
    async with db_manager.session() as db_session:
        yield db_session


__all__ = [
    "DatabaseManager",
    "db_manager",
    "get_db",
    "get_db_url",
]
