"""Nexus OS — Tools shared package."""

from dataclasses import dataclass
from typing import Callable, Any


@dataclass
class ToolSpec:
    name: str
    description: str
    handler: Callable[..., Any] | None = None
