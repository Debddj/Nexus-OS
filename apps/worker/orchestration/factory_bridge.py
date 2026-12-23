"""Nexus OS — Unified Central Intelligence → Software Factory bridge (Phase 5.5 Stage 3)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from apps.worker.graphs.state import IntentCategory, NexusState
from apps.worker.runtime.agent_executor import DynamicAgentExecutor
from apps.worker.runtime.agent_handler import register_agent_handler
from apps.worker.runtime.llm_specialists import SpecialistAgentSuite
from apps.worker.workflows.repo_indexer import RepositoryIndexer
from apps.worker.workflows.software_factory import FactoryRunResult, SoftwareFactoryRunner
from packages.execution_runtime import (
    ExecutionContext,
    ExecutionRequest,
    ExecutionTarget,
    UnifiedExecutionManager,
)


class UnifiedFactoryExecutionHandler:
    """Connects CentralIntelligence's LangGraph execution node directly to SoftwareFactoryRunner."""

    def __init__(
        self,
        *,
        workspaces_root: Path,
        executor: DynamicAgentExecutor | None = None,
        factory_runner: SoftwareFactoryRunner | None = None,
        repo_indexer: RepositoryIndexer | None = None,
        execution_manager: UnifiedExecutionManager | None = None,
    ) -> None:
        self.workspaces_root = workspaces_root.resolve()
        self.executor = executor or DynamicAgentExecutor()
        self.specialists = SpecialistAgentSuite(self.executor)
        self.factory_runner = factory_runner or SoftwareFactoryRunner()
        self.repo_indexer = repo_indexer or RepositoryIndexer()
        self.execution_manager = execution_manager or UnifiedExecutionManager()
        if not self.execution_manager.has_handler(ExecutionTarget.AGENT):
            register_agent_handler(self.execution_manager, self.executor)

    async def handle(self, state: NexusState) -> dict[str, Any]:
        """Execute a LangGraph NexusState via the unified factory/runtime pipeline."""
        if state.intent != IntentCategory.SOFTWARE_DEVELOPMENT.value:
            # Non-factory intents run through the unified runtime, which owns
            # policy, resource admission, correlation, and evaluation around
            # the shared DynamicAgentExecutor.
            target_agent = state.current_agent or (state.assigned_agents or ["ceo_supervisor"])[0]
            summary = f"Handled '{state.intent}' via {target_agent}."
            unified = await self.execution_manager.execute(
                ExecutionRequest(
                    target=ExecutionTarget.AGENT,
                    operation=f"handle_{state.intent}",
                    payload={
                        "run_id": state.thread_id,
                        "objective": state.user_request,
                        "repository_summary": state.context.get("project") or {},
                        "prior_outputs": {
                            "intent": state.intent,
                            "workflow_type": state.workflow_type,
                        },
                        "fallback_fn": lambda: {"summary": summary},
                    },
                    context=ExecutionContext(
                        project_id=state.project_id,
                        task_id=state.request_id,
                        agent_id=target_agent,
                        trace_id=state.request_id,
                        permission_level="workspace_write",
                    ),
                    required_permission="workspace_write",
                )
            )
            raw_agent_result = unified.output
            is_fallback = raw_agent_result == {"summary": summary}
            executed = unified.status == "completed"
            accepted = executed and unified.evaluation_status != "failed"
            task_record = {
                "title": state.user_request[:80],
                "agent_id": target_agent,
                "status": unified.evaluation_status if executed else unified.status,
                "execution_status": unified.status,
                "evaluation_status": unified.evaluation_status,
                "quality_score": unified.quality_score,
                "recovery_required": unified.recovery_required,
                "correlation_id": unified.correlation_id,
                "mode": "fallback" if is_fallback else "llm",
            }
            if accepted:
                return {
                    "completed_tasks": [task_record],
                    "failed_tasks": [],
                    "tokens_used_delta": 0,
                    "error": None,
                    "summary": (
                        f"Executed '{state.intent}' via unified runtime "
                        f"({unified.status}, evaluation={unified.evaluation_status})."
                    ),
                }
            failure_error = (
                unified.error
                or unified.recovery_recommendation
                or f"Evaluation failed (evaluation_status={unified.evaluation_status})."
            )
            return {
                "completed_tasks": [],
                "failed_tasks": [{**task_record, "error": failure_error}],
                "tokens_used_delta": 0,
                "error": failure_error,
                "summary": (
                    f"Executed '{state.intent}' via unified runtime "
                    f"({unified.status}, evaluation={unified.evaluation_status})."
                ),
            }

        project_slug = state.project_id or state.request_id
        workspace = self.workspaces_root / project_slug
        workspace.mkdir(parents=True, exist_ok=True)
        repo_ctx = self.repo_indexer.scan(workspace)

        result: FactoryRunResult = await self.factory_runner.run(
            project_name=str(state.metadata.get("project_name") or project_slug),
            request=state.user_request,
            workspace_path=workspace,
        )
        completed = [
            {
                "task_id": t.task_id,
                "title": t.title,
                "agent_id": t.assigned_agent,
                "status": t.status,
            }
            for t in result.tasks
            if t.status == "completed"
        ]
        failed = [
            {
                "task_id": t.task_id,
                "title": t.title,
                "agent_id": t.assigned_agent,
                "error": t.error,
            }
            for t in result.tasks
            if t.status == "failed"
        ]
        artifacts = [
            {"name": doc, "path": str(workspace / doc), "type": "documentation"}
            for doc in (result.delivery.documents if result.delivery else [])
        ]
        return {
            "completed_tasks": completed,
            "failed_tasks": failed,
            "artifacts": artifacts,
            "tokens_used_delta": 0,
            "error": result.escalation_reason if result.status != "completed" else None,
            "summary": (
                f"Factory run {result.run_id} finished with status '{result.status}' "
                f"(languages={repo_ctx.get('languages', [])})."
            ),
            "factory_run_id": result.run_id,
        }
