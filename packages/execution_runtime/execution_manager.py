"""Nexus OS — Unified Execution Manager (Improvements 1 & 2)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

from packages.evaluations.dev_loop import evaluate_execution
from packages.execution_runtime.event_handler import RuntimeEvent, RuntimeEventHandler
from packages.execution_runtime.execution_request import ExecutionRequest, ExecutionTarget
from packages.execution_runtime.execution_result import ExecutionResult
from packages.execution_runtime.policy_engine import PolicyEngine
from packages.execution_runtime.resource_manager import ResourceManager

TargetHandler = Callable[[ExecutionRequest], Awaitable[Any]]


class UnifiedExecutionManager:
    """Single execution interface for Central Intelligence, Factory, Tools, Models, Sandboxes, and Media."""

    def __init__(
        self,
        *,
        policy_engine: PolicyEngine | None = None,
        resource_manager: ResourceManager | None = None,
        event_handler: RuntimeEventHandler | None = None,
    ) -> None:
        self.policy_engine = policy_engine or PolicyEngine()
        self.resource_manager = resource_manager or ResourceManager()
        self.event_handler = event_handler or RuntimeEventHandler()
        self._handlers: dict[ExecutionTarget, TargetHandler] = {}

    def register_handler(self, target: ExecutionTarget, handler: TargetHandler) -> None:
        self._handlers[target] = handler

    async def execute(self, request: ExecutionRequest) -> ExecutionResult:
        policy = self.policy_engine.evaluate(request)
        if policy.decision != "allow":
            status = "approval_required" if policy.decision == "require_approval" else "denied"
            res = ExecutionResult(
                request_id=request.request_id,
                target=request.target.value,
                operation=request.operation,
                status=status,
                error=policy.reason,
                policy_decision=policy.decision,
            )
            await self.event_handler.emit(
                RuntimeEvent(
                    event_type=f"execution.{status}",
                    request_id=request.request_id,
                    target=request.target.value,
                    operation=request.operation,
                    agent_id=request.context.agent_id,
                    payload={"reason": policy.reason},
                )
            )
            return res

        admission = self.resource_manager.check_admission(
            target=request.target.value,
            provider=request.preferred_provider,
            estimated_cost_usd=request.estimated_cost_usd,
            remaining_budget_usd=request.context.model_budget_remaining_usd,
        )
        if not admission.allowed:
            res = ExecutionResult(
                request_id=request.request_id,
                target=request.target.value,
                operation=request.operation,
                status="throttled",
                error=admission.reason,
                policy_decision=policy.decision,
                resource_decision="throttled",
            )
            await self.event_handler.emit(
                RuntimeEvent(
                    event_type="execution.throttled",
                    request_id=request.request_id,
                    target=request.target.value,
                    operation=request.operation,
                    agent_id=request.context.agent_id,
                    payload={"reason": admission.reason},
                )
            )
            return res

        handler = self._handlers.get(request.target)
        if handler is None:
            return ExecutionResult(
                request_id=request.request_id,
                target=request.target.value,
                operation=request.operation,
                status="failed",
                error=f"No handler registered for target '{request.target.value}'.",
            )

        is_model = request.target in (ExecutionTarget.MODEL, ExecutionTarget.AGENT)
        is_sandbox = request.target == ExecutionTarget.SANDBOX
        if is_model:
            self.resource_manager.acquire_model_slot()
        if is_sandbox:
            self.resource_manager.acquire_sandbox()

        await self.event_handler.emit(
            RuntimeEvent(
                event_type="execution.started",
                request_id=request.request_id,
                target=request.target.value,
                operation=request.operation,
                agent_id=request.context.agent_id,
            )
        )
        start = time.monotonic()
        try:
            output = await asyncio.wait_for(handler(request), timeout=request.timeout_seconds)
            duration_ms = int((time.monotonic() - start) * 1000)
            eval_rec = evaluate_execution(
                role=request.context.agent_id,
                input_request=request.operation,
                expected_result=request.expected_result or f"Successful {request.operation}",
                actual_result=output,
            )
            res = ExecutionResult(
                request_id=request.request_id,
                target=request.target.value,
                operation=request.operation,
                status="completed",
                output=output,
                duration_ms=duration_ms,
                cost_usd=request.estimated_cost_usd,
                evaluation=eval_rec.model_dump(mode="json"),
            )
        except TimeoutError:
            duration_ms = int((time.monotonic() - start) * 1000)
            res = ExecutionResult(
                request_id=request.request_id,
                target=request.target.value,
                operation=request.operation,
                status="timed_out",
                error=f"Timed out after {request.timeout_seconds}s.",
                duration_ms=duration_ms,
            )
        except Exception as exc:
            duration_ms = int((time.monotonic() - start) * 1000)
            eval_rec = evaluate_execution(
                role=request.context.agent_id,
                input_request=request.operation,
                expected_result=request.expected_result or f"Successful {request.operation}",
                actual_result={"error": str(exc)},
                error=str(exc),
            )
            res = ExecutionResult(
                request_id=request.request_id,
                target=request.target.value,
                operation=request.operation,
                status="failed",
                error=str(exc),
                duration_ms=duration_ms,
                evaluation=eval_rec.model_dump(mode="json"),
            )
        finally:
            if is_model:
                self.resource_manager.release_model_slot()
            if is_sandbox:
                self.resource_manager.release_sandbox()

        await self.event_handler.emit(
            RuntimeEvent(
                event_type=f"execution.{res.status}",
                request_id=request.request_id,
                target=request.target.value,
                operation=request.operation,
                agent_id=request.context.agent_id,
                payload={"duration_ms": res.duration_ms, "error": res.error},
            )
        )
        return res
