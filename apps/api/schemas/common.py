"""Common Pydantic response models for Nexus OS API."""

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str
    version: str
    service: str
