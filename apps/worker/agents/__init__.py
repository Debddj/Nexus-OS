"""Worker agent implementations and Supervisor coordination."""

from dataclasses import dataclass

from apps.worker.agents.supervisor import SupervisorAgent


@dataclass
class WorkerAgentSpec:
    name: str
    role: str
    model: str = "claude-sonnet-4"


__all__ = ["SupervisorAgent", "WorkerAgentSpec"]
