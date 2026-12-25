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
        if not self.execution_manager.has_handler(ExecutionTarget.WORKFLOW):
            self.execution_manager.register_handler(
                ExecutionTarget.WORKFLOW, self._execute_factory_workflow
            )

    async def _execute_factory_workflow(self, request: ExecutionRequest) -> dict[str, Any]:
        payload = request.payload
        workspace = Path(str(payload["workspace_path"]))
        result: FactoryRunResult = await self.factory_runner.run(
            project_name=str(payload.get("project_name") or "factory-project"),
            request=str(payload.get("request") or ""),
            workspace_path=workspace,
        )
        repo_ctx = self.repo_indexer.scan(workspace) if workspace.exists() else {}
        # Return a JSON-safe summary so evaluation outcomes can be persisted.
        return {
            "status": result.status,
            "run_id": result.run_id,
            "escalation_reason": result.escalation_reason,
            "failed_task_ids": [t.task_id for t in result.tasks if t.status == "failed"],
            "tasks": [
                {
                    "task_id": t.task_id,
                    "title": t.title,
                    "assigned_agent": t.assigned_agent,
                    "status": t.status,
                    "error": t.error,
                }
                for t in result.tasks
            ],
            "documents": list(result.delivery.documents) if result.delivery else [],
            "workspace_path": str(workspace),
            "repo_context": repo_ctx,
        }

    def _failed_workflow_outcome(
        self, state: NexusState, unified: Any
    ) -> dict[str, Any]:
        error = (
            unified.error
            or unified.recovery_recommendation
            or f"Factory execution ended with status '{unified.status}'."
        )
        return {
            "completed_tasks": [],
            "failed_tasks": [
                {
                    "task_id": "software_factory",
                    "title": state.user_request[:80],
                    "agent_id": "software_factory",
                    "error": error,
                    "execution_status": unified.status,
                    "evaluation_status": unified.evaluation_status,
                    "recovery_required": unified.recovery_required,
                    "correlation_id": unified.correlation_id,
                }
            ],
            "artifacts": [],
            "tokens_used_delta": 0,
            "error": error,
            "summary": (
                f"Factory run did not execute via unified runtime "
                f"({unified.status}, evaluation={unified.evaluation_status})."
            ),
        }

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
        project_name = str(state.metadata.get("project_name") or project_slug)

        unified = await self.execution_manager.execute(
            ExecutionRequest(
                target=ExecutionTarget.WORKFLOW,
                operation="run_software_factory",
                expected_result="Software factory run completed with all required artifacts.",
                payload={
                    "project_name": project_name,
                    "request": state.user_request,
                    "workspace_path": str(workspace),
                    "run_id": state.thread_id,
                },
                context=ExecutionContext(
                    project_id=state.project_id,
                    task_id=state.request_id,
                    agent_id="software_factory",
                    trace_id=state.request_id,
                    permission_level="workspace_write",
                ),
                required_permission="workspace_write",
            )
        )
        output = unified.output if isinstance(unified.output, dict) else {}
        tasks = output.get("tasks") if isinstance(output.get("tasks"), list) else []
        completed = [
            {
                "task_id": t.get("task_id"),
                "title": t.get("title"),
                "agent_id": t.get("assigned_agent"),
                "status": t.get("status"),
            }
            for t in tasks
            if isinstance(t, dict) and t.get("status") == "completed"
        ]
        failed = [
            {
                "task_id": t.get("task_id"),
                "title": t.get("title"),
                "agent_id": t.get("assigned_agent"),
                "error": t.get("error"),
            }
            for t in tasks
            if isinstance(t, dict) and t.get("status") == "failed"
        ]
        factory_status = output.get("status")
        factory_run_id = output.get("run_id")
        accepted = (
            unified.status == "completed"
            and unified.evaluation_status != "failed"
            and factory_status in (None, "completed")
        )
        if not accepted:
            failure_error = (
                unified.error
                or output.get("escalation_reason")
                or unified.recovery_recommendation
                or f"Software factory run finished with status '{factory_status or unified.status}'."
            )
            if not failed:
                failed = [
                    {
                        "task_id": "software_factory",
                        "title": state.user_request[:80],
                        "agent_id": "software_factory",
                        "error": failure_error,
                    }
                ]
            return {
                "completed_tasks": completed,
                "failed_tasks": failed,
                "artifacts": [],
                "tokens_used_delta": 0,
                "error": failure_error,
                "summary": (
                    f"Factory run {factory_run_id or state.thread_id} failed via unified runtime "
                    f"({unified.status}, evaluation={unified.evaluation_status})."
                ),
                "evaluation": unified.evaluation,
                "evaluation_status": unified.evaluation_status,
                "quality_score": unified.quality_score,
                "recovery_required": unified.recovery_required,
                "recovery_recommendation": unified.recovery_recommendation,
                "correlation_id": unified.correlation_id,
                "execution_id": unified.metadata.get("execution_id"),
                **({"factory_run_id": factory_run_id} if factory_run_id else {}),
            }

        documents = output.get("documents") if isinstance(output.get("documents"), list) else []
        artifacts = [
            {"name": doc, "path": str(workspace / doc), "type": "documentation"}
            for doc in documents
        ]
        repo_ctx = output.get("repo_context") if isinstance(output.get("repo_context"), dict) else {}
        return {
            "completed_tasks": completed,
            "failed_tasks": failed,
            "artifacts": artifacts,
            "tokens_used_delta": 0,
            "error": None,
            "summary": (
                f"Factory run {factory_run_id} finished with status '{factory_status}' "
                f"(languages={repo_ctx.get('languages', [])})."
            ),
            "evaluation": unified.evaluation,
            "evaluation_status": unified.evaluation_status,
            "quality_score": unified.quality_score,
            "recovery_required": unified.recovery_required,
            "correlation_id": unified.correlation_id,
            "execution_id": unified.metadata.get("execution_id"),
            **({"factory_run_id": factory_run_id} if factory_run_id else {}),
        }
