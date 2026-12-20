"""Nexus OS — Dynamic Agent Execution Engine (Phase 5.5 Stage 1)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict

from apps.worker.runtime.agent_context import AgentRuntimeContext
from apps.worker.runtime.agent_factory import AgentFactory
from apps.worker.runtime.execution_manager import ExecutionManager
from apps.worker.runtime.output_validator import OutputValidator
from apps.worker.runtime.prompt_builder import PromptBuilder
from packages.provider_adapters import LiteLLMGatewayAdapter, ModelProvider, ModelRequest

T = TypeVar("T", bound=BaseModel)

ToolInvokerFn = Callable[[str, str, dict[str, Any]], Awaitable[dict[str, Any]]]


class AgentExecutionResult(BaseModel, Generic[T]):
    """Outcome of executing a registered agent through DynamicAgentExecutor."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    execution_id: str
    agent_id: str
    model_id: str
    mode: str = "llm"  # llm | fallback
    status: str = "completed"
    output: Any = None
    raw_text: str = ""
    attempts: int = 1
    latency_ms: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    routing_reason: str = ""
    error: str | None = None


class DynamicAgentExecutor:
    """Shared runtime executing any registered agent via the LiteLLM/Provider Adapter gateway."""

    def __init__(
        self,
        *,
        factory: AgentFactory | None = None,
        provider: ModelProvider | None = None,
        prompt_builder: PromptBuilder | None = None,
        validator: OutputValidator | None = None,
        execution_manager: ExecutionManager | None = None,
        tool_invoker: ToolInvokerFn | None = None,
    ) -> None:
        self.factory = factory or AgentFactory()
        self.provider: ModelProvider = provider or LiteLLMGatewayAdapter()
        self.prompt_builder = prompt_builder or PromptBuilder()
        self.validator = validator or OutputValidator()
        self.execution_manager = execution_manager or ExecutionManager()
        self.tool_invoker = tool_invoker

    async def execute(
        self,
        agent_id: str,
        context: AgentRuntimeContext,
        *,
        output_model: type[T] | None = None,
        model_override: str | None = None,
        timeout_seconds: float | None = None,
        max_validation_retries: int = 1,
        fallback_fn: Callable[[], T | Any] | None = None,
        correlation_id: str | None = None,
    ) -> AgentExecutionResult[T]:
        resolved = self.factory.load(
            agent_id,
            model_override=model_override,
            requested_tools=context.available_tools or None,
        )
        timeout = timeout_seconds or float(resolved.definition.max_execution_time_seconds)
        record = self.execution_manager.start(
            agent_id=agent_id,
            model_id=resolved.selected_model,
            run_id=context.run_id,
            task_id=context.task_id,
            mode="llm",
            correlation_id=correlation_id or context.metadata.get("correlation_id"),
        )

        if self.execution_manager.is_run_cancelled(context.run_id):
            self.execution_manager.finish(record.execution_id, status="cancelled", error="Run cancelled.")
            return AgentExecutionResult(
                execution_id=record.execution_id,
                agent_id=agent_id,
                model_id=resolved.selected_model,
                status="cancelled",
                routing_reason=resolved.routing_reason,
                error="Run cancelled.",
            )

        start_time = time.monotonic()
        extra_instruction: str | None = None
        attempts = 0
        total_prompt = 0
        total_completion = 0
        last_error: str | None = None

        while attempts <= max_validation_retries:
            attempts += 1
            sys_prompt, messages = self.prompt_builder.build_messages(
                resolved.definition,
                context.model_copy(update={"available_tools": resolved.authorized_tools}),
                output_model=output_model,
                extra_instruction=extra_instruction,
            )
            req = ModelRequest(
                model=resolved.selected_model,
                messages=messages,
                system_prompt=sys_prompt,
                temperature=context.temperature,
                max_tokens=context.max_tokens,
                timeout_seconds=timeout,
                request_id=record.execution_id,
                response_format=output_model,
                metadata={"agent_id": agent_id, "task_id": context.task_id or ""},
            )
            try:
                response = await asyncio.wait_for(self.provider.generate(req), timeout=timeout)
            except TimeoutError:
                last_error = f"Agent '{agent_id}' timed out after {timeout}s."
                latency_ms = int((time.monotonic() - start_time) * 1000)
                if fallback_fn is not None:
                    self.execution_manager.finish(
                        record.execution_id,
                        status="completed",
                        attempts=attempts,
                        latency_ms=latency_ms,
                        error=last_error,
                    )
                    return AgentExecutionResult(
                        execution_id=record.execution_id,
                        agent_id=agent_id,
                        model_id=resolved.selected_model,
                        mode="fallback",
                        status="completed",
                        output=fallback_fn(),
                        attempts=attempts,
                        latency_ms=latency_ms,
                        routing_reason=resolved.routing_reason,
                        error=last_error,
                    )
                self.execution_manager.finish(
                    record.execution_id,
                    status="timed_out",
                    attempts=attempts,
                    latency_ms=latency_ms,
                    error=last_error,
                )
                return AgentExecutionResult(
                    execution_id=record.execution_id,
                    agent_id=agent_id,
                    model_id=resolved.selected_model,
                    status="timed_out",
                    attempts=attempts,
                    latency_ms=latency_ms,
                    routing_reason=resolved.routing_reason,
                    error=last_error,
                )
            except Exception as exc:
                last_error = str(exc)
                latency_ms = int((time.monotonic() - start_time) * 1000)
                if fallback_fn is not None:
                    self.execution_manager.finish(
                        record.execution_id,
                        status="completed",
                        attempts=attempts,
                        latency_ms=latency_ms,
                        error=last_error,
                    )
                    return AgentExecutionResult(
                        execution_id=record.execution_id,
                        agent_id=agent_id,
                        model_id=resolved.selected_model,
                        mode="fallback",
                        status="completed",
                        output=fallback_fn(),
                        attempts=attempts,
                        latency_ms=latency_ms,
                        routing_reason=resolved.routing_reason,
                        error=last_error,
                    )
                self.execution_manager.finish(
                    record.execution_id,
                    status="failed",
                    attempts=attempts,
                    latency_ms=latency_ms,
                    error=last_error,
                )
                return AgentExecutionResult(
                    execution_id=record.execution_id,
                    agent_id=agent_id,
                    model_id=resolved.selected_model,
                    status="failed",
                    attempts=attempts,
                    latency_ms=latency_ms,
                    routing_reason=resolved.routing_reason,
                    error=last_error,
                )

            usage = getattr(response, "usage", None)
            if isinstance(usage, dict):
                total_prompt += int(usage.get("prompt_tokens") or 0)
                total_completion += int(usage.get("completion_tokens") or 0)
            elif usage is not None:
                total_prompt += int(getattr(usage, "prompt_tokens", 0) or 0)
                total_completion += int(getattr(usage, "completion_tokens", 0) or 0)
            else:
                total_prompt += int(getattr(response, "prompt_tokens", 0) or 0)
                total_completion += int(getattr(response, "completion_tokens", 0) or 0)

            raw_text = str(getattr(response, "content", "") or "")
            validation = self.validator.validate(raw_text, output_model)
            if validation.valid:
                latency_ms = int((time.monotonic() - start_time) * 1000)
                self.execution_manager.finish(
                    record.execution_id,
                    status="completed",
                    attempts=attempts,
                    prompt_tokens=total_prompt,
                    completion_tokens=total_completion,
                    latency_ms=latency_ms,
                )
                return AgentExecutionResult(
                    execution_id=record.execution_id,
                    agent_id=agent_id,
                    model_id=resolved.selected_model,
                    mode="llm",
                    status="completed",
                    output=validation.parsed,
                    raw_text=raw_text,
                    attempts=attempts,
                    latency_ms=latency_ms,
                    prompt_tokens=total_prompt,
                    completion_tokens=total_completion,
                    routing_reason=resolved.routing_reason,
                )

            last_error = validation.error_message
            extra_instruction = (
                f"Previous output failed validation: {last_error}. "
                "Return ONLY valid JSON matching the exact schema."
            )

        latency_ms = int((time.monotonic() - start_time) * 1000)
        if fallback_fn is not None:
            self.execution_manager.finish(
                record.execution_id,
                status="completed",
                attempts=attempts,
                prompt_tokens=total_prompt,
                completion_tokens=total_completion,
                latency_ms=latency_ms,
                error=last_error,
            )
            return AgentExecutionResult(
                execution_id=record.execution_id,
                agent_id=agent_id,
                model_id=resolved.selected_model,
                mode="fallback",
                status="completed",
                output=fallback_fn(),
                attempts=attempts,
                latency_ms=latency_ms,
                prompt_tokens=total_prompt,
                completion_tokens=total_completion,
                routing_reason=resolved.routing_reason,
                error=last_error,
            )

        self.execution_manager.finish(
            record.execution_id,
            status="failed",
            attempts=attempts,
            prompt_tokens=total_prompt,
            completion_tokens=total_completion,
            latency_ms=latency_ms,
            error=last_error,
        )
        return AgentExecutionResult(
            execution_id=record.execution_id,
            agent_id=agent_id,
            model_id=resolved.selected_model,
            status="failed",
            attempts=attempts,
            latency_ms=latency_ms,
            prompt_tokens=total_prompt,
            completion_tokens=total_completion,
            routing_reason=resolved.routing_reason,
            error=last_error,
        )
