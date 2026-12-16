"""Task orchestration coordinator for background agent runs."""

from dataclasses import dataclass


@dataclass
class OrchestrationTask:
    task_id: str
    agent_id: str
    payload: dict
    status: str = "queued"
