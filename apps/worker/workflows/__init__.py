"""Multi-step workflow definitions and schedules."""

from dataclasses import dataclass, field


@dataclass
class WorkflowDefinition:
    workflow_id: str
    name: str
    steps: list[str] = field(default_factory=list)
