"""Nexus OS — Bridge between UnifiedExecutionManager and DynamicAgentExecutor.

Execution hierarchy::

    UnifiedExecutionManager            (policy, admission, identity, events, evaluation)
              |
        AgentExecutionHandler          (translates ExecutionRequest -> agent runtime)
              |
        DynamicAgentExecutor           (reasoning, prompt construction, validation)
              |
        AgentExecutionTracker          (agent-local execution records only)
              |
        ModelProvider / Sandbox

The handler is registered for ``ExecutionTarget.AGENT`` so the unified runtime
owns the cross-system lifecycle while the executor retains domain-specific
agent behavior.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from apps.worker.runtime.agent_context import AgentRuntimeContext
from apps.worker.runtime.agent_executor import DynamicAgentExecutor
from packages.execution_runtime import ExecutionRequest, ExecutionTarget, UnifiedExecutionManager


class AgentExecutionHandler:
    """Adapts a :class:`DynamicAgentExecutor` to the unified runtime target-handler contract."""

    def __init__(
        self,
        executor: DynamicAgentExecutor,
        *,
        output_model: type[BaseModel] | None = None,
        default_max_validation_retries: int = 1,
    ) -> None:
        self.executor = executor
        self.output_model = output_model
        self.default_max_validation_retries = default_max_validation_retries

    def register_on(self, manager: UnifiedExecutionManager) -> AgentExecutionHandler:
        manager.register_handler(ExecutionTarget.AGENT, self.handle)
        return self

    async def handle(self, request: ExecutionRequest) -> Any:
        payload = request.payload
        correlation_id = request.context.trace_id or request.request_id
        context = AgentRuntimeContext(
            run_id=payload.get("run_id") or request.context.task_id,
            task_id=request.context.task_id,
            project_name=request.context.project_id or "",
            workspace_path=request.context.workspace_path,
            objective=str(payload.get("objective") or request.operation),
            repository_summary=dict(payload.get("repository_summary") or {}),
            relevant_files=list(payload.get("relevant_files") or []),
            prior_outputs=dict(payload.get("prior_outputs") or {}),
            available_tools=list(payload.get("available_tools") or []),
            permission_ceiling=request.context.permission_level,
            max_tokens=int(payload.get("max_tokens") or 4096),
            temperature=float(payload.get("temperature") if payload.get("temperature") is not None else 0.2),
            metadata={**request.context.metadata, "correlation_id": correlation_id},
        )

        output_model = self.output_model
        if "output_model" in payload and isinstance(payload["output_model"], type):
            output_model = payload["output_model"]

        result = await self.executor.execute(
            request.context.agent_id,
            context,
            output_model=output_model,  # type: ignore[arg-type]
            model_override=payload.get("model_override"),
            timeout_seconds=request.timeout_seconds,
            max_validation_retries=int(
                payload.get("max_validation_retries", self.default_max_validation_retries)
            ),
            fallback_fn=payload.get("fallback_fn"),
            correlation_id=correlation_id,
        )

        if result.status != "completed":
            raise RuntimeError(result.error or f"Agent execution ended with status '{result.status}'.")

        if isinstance(result.output, BaseModel):
            return result.output.model_dump(mode="json")
        return result.output


def register_agent_handler(
    manager: UnifiedExecutionManager,
    executor: DynamicAgentExecutor,
    *,
    output_model: type[BaseModel] | None = None,
) -> AgentExecutionHandler:
    """Register a DynamicAgentExecutor as the unified runtime's agent target handler."""
    return AgentExecutionHandler(executor, output_model=output_model).register_on(manager)
