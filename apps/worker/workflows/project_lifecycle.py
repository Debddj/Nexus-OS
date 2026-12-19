"""Nexus OS — 10-State Project Lifecycle State Machine (Improvement 6)."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ProjectStage(str, Enum):
    CREATED = "CREATED"
    REQUIREMENTS = "REQUIREMENTS"
    PLANNING = "PLANNING"
    DEVELOPMENT = "DEVELOPMENT"
    INTEGRATION = "INTEGRATION"
    TESTING = "TESTING"
    REVIEW = "REVIEW"
    DELIVERY = "DELIVERY"
    DEPLOYED = "DEPLOYED"
    MAINTENANCE = "MAINTENANCE"


STAGE_ORDER: list[ProjectStage] = list(ProjectStage)

# Allowed forward transitions + maintenance iteration back to REQUIREMENTS/PLANNING/DEVELOPMENT
ALLOWED_TRANSITIONS: dict[ProjectStage, set[ProjectStage]] = {
    ProjectStage.CREATED: {ProjectStage.REQUIREMENTS},
    ProjectStage.REQUIREMENTS: {ProjectStage.PLANNING},
    ProjectStage.PLANNING: {ProjectStage.DEVELOPMENT},
    ProjectStage.DEVELOPMENT: {ProjectStage.INTEGRATION, ProjectStage.TESTING},
    ProjectStage.INTEGRATION: {ProjectStage.TESTING, ProjectStage.DEVELOPMENT},
    ProjectStage.TESTING: {ProjectStage.REVIEW, ProjectStage.DEVELOPMENT},
    ProjectStage.REVIEW: {ProjectStage.DELIVERY, ProjectStage.DEVELOPMENT},
    ProjectStage.DELIVERY: {ProjectStage.DEPLOYED, ProjectStage.MAINTENANCE},
    ProjectStage.DEPLOYED: {ProjectStage.MAINTENANCE},
    ProjectStage.MAINTENANCE: {
        ProjectStage.REQUIREMENTS,
        ProjectStage.PLANNING,
        ProjectStage.DEVELOPMENT,
        ProjectStage.TESTING,
    },
}


class LifecycleTransition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_stage: ProjectStage
    to_stage: ProjectStage
    actor: str
    note: str = ""
    artifacts: list[str] = Field(default_factory=list)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ProjectLifecycleState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str
    name: str
    current_stage: ProjectStage = ProjectStage.CREATED
    history: list[LifecycleTransition] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)

    def transition(
        self,
        to_stage: ProjectStage,
        *,
        actor: str = "ceo_supervisor",
        note: str = "",
        artifacts: list[str] | None = None,
    ) -> LifecycleTransition:
        allowed = ALLOWED_TRANSITIONS.get(self.current_stage, set())
        if to_stage not in allowed:
            raise ValueError(
                f"Invalid project transition {self.current_stage.value} -> {to_stage.value}. "
                f"Allowed: {[s.value for s in allowed]}"
            )
        entry = LifecycleTransition(
            from_stage=self.current_stage,
            to_stage=to_stage,
            actor=actor,
            note=note,
            artifacts=list(artifacts or []),
        )
        self.history.append(entry)
        self.current_stage = to_stage
        return entry
