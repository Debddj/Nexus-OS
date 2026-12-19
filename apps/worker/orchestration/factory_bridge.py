"""Nexus OS — Unified Central Intelligence → Software Factory bridge (Phase 5.5 Stage 3)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from apps.worker.graphs.state import IntentCategory, NexusState
from apps.worker.runtime.agent_executor import DynamicAgentExecutor
from apps.worker.runtime.llm_specialists import SpecialistAgentSuite
from apps.worker.workflows.repo_indexer import RepositoryIndexer
from apps.worker.workflows.software_factory import FactoryRunResult, SoftwareFactoryRunner


class UnifiedFactoryExecutionHandler:
    """Connects CentralIntelligence's LangGraph execution node directly to SoftwareFactoryRunner."""

    def __init__(
        self,
        *,
        workspaces_root: Path,
        executor: DynamicAgentExecutor | None = None,
        factory_runner: SoftwareFactoryRunner | None = None,
        repo_indexer: RepositoryIndexer | None = None,
    ) -> None:
        self.workspaces_root = workspaces_root.resolve()
        self.executor = executor or DynamicAgentExecutor()
        self.specialists = SpecialistAgentSuite(self.executor)
        self.factory_runner = factory_runner or SoftwareFactoryRunner()
        self.repo_indexer = repo_indexer or RepositoryIndexer()

    async def handle(self, state: NexusState) -> dict[str, Any]:
        """Execute a LangGraph NexusState via the unified factory/runtime pipeline."""
        if state.intent != IntentCategory.SOFTWARE_DEVELOPMENT.value:
            # Non-factory intents run through the same shared DynamicAgentExecutor
            target_agent = state.current_agent or (state.assigned_agents or ["ceo_supervisor"])[0]
            res = await self.executor.execute(
                target_agent,
                _state_to_runtime_context(state),
                fallback_fn=lambda: {
                    "summary": f"Handled '{state.intent}' via {target_agent}.",
                },
            )
            return {
                "completed_tasks": [
                    {
                        "title": state.user_request[:80],
                        "agent_id": res.agent_id,
                        "status": res.status,
                        "mode": res.mode,
                    }
                ],
                "failed_tasks": [],
                "tokens_used_delta": res.prompt_tokens + res.completion_tokens,
                "error": None if res.status == "completed" else res.error,
                "summary": f"Executed '{state.intent}' using shared runtime ({res.mode}).",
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


def _state_to_runtime_context(state: NexusState):
    from apps.worker.runtime.agent_context import AgentRuntimeContext

    return AgentRuntimeContext(
        run_id=state.thread_id,
        task_id=state.request_id,
        objective=state.user_request,
        repository_summary=state.context.get("project") or {},
        prior_outputs={"intent": state.intent, "workflow_type": state.workflow_type},
    )
