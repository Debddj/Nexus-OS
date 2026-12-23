"""Common Pydantic response models for Nexus OS API."""

from typing import Any

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: str
    version: str
    service: str
    database: str = "healthy"
    checks: dict[str, Any] = Field(default_factory=dict)


class DeleteResponse(BaseModel):
    deleted: bool = True
    id: str | None = None
