"""Worker agent implementations and lifecycle interfaces."""

from dataclasses import dataclass


@dataclass
class WorkerAgentSpec:
    name: str
    role: str
    model: str = "claude-sonnet-4"
