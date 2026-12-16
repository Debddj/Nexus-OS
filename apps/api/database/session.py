"""Database configuration helpers for Nexus OS API."""

from config import settings


def get_db_url() -> str:
    """Return the configured async database URL."""
    return settings.DATABASE_URL
