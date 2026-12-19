"""Nexus OS — Stage 2 LLM-powered specialist runner for all 11 factory roles."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from apps.worker.runtime.agent_context import AgentRuntimeContext
from apps.worker.runtime.agent_executor import DynamicAgentExecutor
from apps.worker.workflows.artifacts import (
    ArchitectureSpec,
    CodeReviewReport,
    FactoryTask,
    FailureDiagnostic,
    ProductRequirementsDoc,
    SecurityAuditReport,
)

# All 11 required LLM-powered specialist agent IDs (Phase 5.5 Stage 2)
LLM_SPECIALIST_IDS: tuple[str, ...] = (
    "product_manager",
    "architect",
    "researcher",
    "project_planner",
    "frontend_engineer",
    "backend_engineer",
    "database_engineer",
    "qa_engineer",
    "debugger",
    "code_reviewer",
    "security_auditor",
)


class CodeArtifactBundle(BaseModel):
    """Structured code/file output emitted by coding/database/QA specialists."""

    summary: str
    files: dict[str, str] = Field(default_factory=dict)


class ResearchBrief(BaseModel):
    summary: str
    recommendations: list[str] = Field(default_factory=list)
    tradeoffs: list[str] = Field(default_factory=list)


class TaskPlanOutput(BaseModel):
    tasks: list[FactoryTask]


class SpecialistAgentSuite:
    """Runs all 11 specialist agents through DynamicAgentExecutor (LiteLLM gateway)."""

    def __init__(self, executor: DynamicAgentExecutor) -> None:
        self.executor = executor

    async def generate_prd(self, project_name: str, request: str, *, fallback_fn=None):
        return await self.executor.execute(
            "product_manager",
            AgentRuntimeContext(project_name=project_name, objective=request),
            output_model=ProductRequirementsDoc,
            fallback_fn=fallback_fn,
        )

    async def generate_architecture(
        self,
        prd: ProductRequirementsDoc,
        *,
        repo_summary: dict[str, Any] | None = None,
        fallback_fn=None,
    ):
        return await self.executor.execute(
            "architect",
            AgentRuntimeContext(
                project_name=prd.project_name,
                objective=f"Design technical architecture and ADRs for {prd.project_name}.",
                repository_summary=repo_summary or {},
                prior_outputs={"prd": prd.model_dump(mode="json")},
            ),
            output_model=ArchitectureSpec,
            fallback_fn=fallback_fn,
        )

    async def research(self, topic: str, *, project_name: str = "", fallback_fn=None):
        return await self.executor.execute(
            "researcher",
            AgentRuntimeContext(project_name=project_name, objective=topic),
            output_model=ResearchBrief,
            fallback_fn=fallback_fn,
        )

    async def plan_tasks(
        self,
        prd: ProductRequirementsDoc,
        arch: ArchitectureSpec,
        *,
        fallback_fn=None,
    ):
        return await self.executor.execute(
            "project_planner",
            AgentRuntimeContext(
                project_name=prd.project_name,
                objective=f"Decompose {prd.project_name} into an executable DAG of tasks.",
                prior_outputs={
                    "prd": prd.model_dump(mode="json"),
                    "architecture": arch.model_dump(mode="json"),
                },
            ),
            output_model=TaskPlanOutput,
            fallback_fn=fallback_fn,
        )

    async def execute_code_task(
        self,
        task: FactoryTask,
        *,
        project_name: str,
        repo_summary: dict[str, Any] | None = None,
        relevant_files: list[dict[str, Any]] | None = None,
        fallback_fn=None,
    ):
        return await self.executor.execute(
            task.assigned_agent,
            AgentRuntimeContext(
                task_id=task.task_id,
                project_name=project_name,
                objective=f"{task.title}: {task.description}",
                repository_summary=repo_summary or {},
                relevant_files=relevant_files or [],
                prior_outputs={"acceptance_criteria": task.acceptance_criteria},
            ),
            output_model=CodeArtifactBundle,
            fallback_fn=fallback_fn,
        )

    async def diagnose_failure(self, objective: str, *, relevant_files=None, fallback_fn=None):
        return await self.executor.execute(
            "debugger",
            AgentRuntimeContext(objective=objective, relevant_files=relevant_files or []),
            output_model=FailureDiagnostic,
            fallback_fn=fallback_fn,
        )

    async def review_code(self, objective: str, *, relevant_files=None, fallback_fn=None):
        return await self.executor.execute(
            "code_reviewer",
            AgentRuntimeContext(objective=objective, relevant_files=relevant_files or []),
            output_model=CodeReviewReport,
            fallback_fn=fallback_fn,
        )

    async def audit_security(self, objective: str, *, relevant_files=None, fallback_fn=None):
        return await self.executor.execute(
            "security_auditor",
            AgentRuntimeContext(objective=objective, relevant_files=relevant_files or []),
            output_model=SecurityAuditReport,
            fallback_fn=fallback_fn,
        )
