"""Nexus OS — Unified Execution Manager (Improvements 1 & 2).

This is the single cross-system execution lifecycle owner. Target-specific
handlers (agent executor, model gateway, tool registry, sandbox manager, media
providers) remain responsible for domain logic; this manager owns policy,
atomic resource admission, execution identity, evaluation, events, and status.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

from packages.evaluations.dev_loop import DevEvaluationRecord, evaluate_execution
from packages.execution_runtime.event_handler import RuntimeEvent, RuntimeEventHandler
from packages.execution_runtime.execution_request import ExecutionRequest, ExecutionTarget
from packages.execution_runtime.execution_result import ExecutionResult
from packages.execution_runtime.policy_engine import PolicyEngine
from packages.execution_runtime.resource_manager import (
    ResourceLease,
    ResourceManager,
    ResourceUnavailableError,
)

TargetHandler = Callable[[ExecutionRequest], Awaitable[Any]]


def _evaluation_fields(
    record: DevEvaluationRecord,
) -> dict[str, Any]:
    return {
        "evaluation": record.model_dump(mode="json"),
        "evaluation_status": "passed" if record.passed else "failed",
        "quality_score": record.quality_score,
        "recovery_required": not record.passed,
        "recovery_recommendation": record.recovery_recommendation,
    }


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

    def has_handler(self, target: ExecutionTarget) -> bool:
        return target in self._handlers

    def _correlation_id(self, request: ExecutionRequest) -> str:
        return request.context.trace_id or request.request_id

    async def execute(self, request: ExecutionRequest) -> ExecutionResult:
        correlation_id = self._correlation_id(request)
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
                evaluation_status="not_evaluated",
                correlation_id=correlation_id,
            )
            await self.event_handler.emit(
                RuntimeEvent(
                    event_type=f"execution.{status}",
                    request_id=request.request_id,
                    target=request.target.value,
                    operation=request.operation,
                    agent_id=request.context.agent_id,
                    payload={"reason": policy.reason, "correlation_id": correlation_id},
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
                evaluation_status="not_evaluated",
                correlation_id=correlation_id,
            )
            await self.event_handler.emit(
                RuntimeEvent(
                    event_type="execution.throttled",
                    request_id=request.request_id,
                    target=request.target.value,
                    operation=request.operation,
                    agent_id=request.context.agent_id,
                    payload={"reason": admission.reason, "correlation_id": correlation_id},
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
                evaluation_status="not_evaluated",
                correlation_id=correlation_id,
            )

        is_model = request.target in (ExecutionTarget.MODEL, ExecutionTarget.AGENT)
        is_sandbox = request.target == ExecutionTarget.SANDBOX
        lease_cm = self._capacity_lease(request, is_model=is_model, is_sandbox=is_sandbox)

        try:
            async with lease_cm as _lease:
                return await self._run_with_lease(request, handler, policy.decision, correlation_id)
        except ResourceUnavailableError as exc:
            res = ExecutionResult(
                request_id=request.request_id,
                target=request.target.value,
                operation=request.operation,
                status="throttled",
                error=exc.reason,
                policy_decision=policy.decision,
                resource_decision="throttled",
                evaluation_status="not_evaluated",
                correlation_id=correlation_id,
                metadata={"suggested_delay_seconds": exc.suggested_delay_seconds},
            )
            await self.event_handler.emit(
                RuntimeEvent(
                    event_type="execution.throttled",
                    request_id=request.request_id,
                    target=request.target.value,
                    operation=request.operation,
                    agent_id=request.context.agent_id,
                    payload={
                        "reason": exc.reason,
                        "suggested_delay_seconds": exc.suggested_delay_seconds,
                        "correlation_id": correlation_id,
                    },
                )
            )
            return res

    def _capacity_lease(
        self,
        request: ExecutionRequest,
        *,
        is_model: bool,
        is_sandbox: bool,
    ) -> Any:
        timeout = request.queue_timeout_seconds
        if is_model:
            return self.resource_manager.model_slot(
                provider=request.preferred_provider,
                project_id=request.context.project_id,
                timeout=timeout,
            )
        if is_sandbox:
            return self.resource_manager.sandbox_slot(
                project_id=request.context.project_id,
                timeout=timeout,
            )
        # Non-capacity targets still use an async context manager for uniform handling.
        return _NoLease()

    async def _run_with_lease(
        self,
        request: ExecutionRequest,
        handler: TargetHandler,
        policy_decision: str,
        correlation_id: str,
    ) -> ExecutionResult:
        await self.event_handler.emit(
            RuntimeEvent(
                event_type="execution.started",
                request_id=request.request_id,
                target=request.target.value,
                operation=request.operation,
                agent_id=request.context.agent_id,
                payload={"correlation_id": correlation_id},
            )
        )
        start = time.monotonic()
        expected = request.expected_result or f"Successful {request.operation}"
        try:
            output = await asyncio.wait_for(handler(request), timeout=request.timeout_seconds)
        except TimeoutError:
            duration_ms = int((time.monotonic() - start) * 1000)
            error_msg = f"Timed out after {request.timeout_seconds}s."
            eval_rec = evaluate_execution(
                role=request.context.agent_id,
                input_request=request.operation,
                expected_result=expected,
                actual_result={"error": error_msg},
                error=error_msg,
            )
            res = ExecutionResult(
                request_id=request.request_id,
                target=request.target.value,
                operation=request.operation,
                status="timed_out",
                error=error_msg,
                duration_ms=duration_ms,
                policy_decision=policy_decision,
                correlation_id=correlation_id,
                **_evaluation_fields(eval_rec),
            )
        except asyncio.CancelledError:
            duration_ms = int((time.monotonic() - start) * 1000)
            await self.event_handler.emit(
                RuntimeEvent(
                    event_type="execution.cancelled",
                    request_id=request.request_id,
                    target=request.target.value,
                    operation=request.operation,
                    agent_id=request.context.agent_id,
                    payload={"duration_ms": duration_ms, "correlation_id": correlation_id},
                )
            )
            raise
        except Exception as exc:
            duration_ms = int((time.monotonic() - start) * 1000)
            eval_rec = evaluate_execution(
                role=request.context.agent_id,
                input_request=request.operation,
                expected_result=expected,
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
                policy_decision=policy_decision,
                correlation_id=correlation_id,
                **_evaluation_fields(eval_rec),
            )
        else:
            duration_ms = int((time.monotonic() - start) * 1000)
            eval_rec = evaluate_execution(
                role=request.context.agent_id,
                input_request=request.operation,
                expected_result=expected,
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
                policy_decision=policy_decision,
                correlation_id=correlation_id,
                **_evaluation_fields(eval_rec),
            )

        await self.event_handler.emit(
            RuntimeEvent(
                event_type=f"execution.{res.status}",
                request_id=request.request_id,
                target=request.target.value,
                operation=request.operation,
                agent_id=request.context.agent_id,
                payload={
                    "duration_ms": res.duration_ms,
                    "error": res.error,
                    "evaluation_status": res.evaluation_status,
                    "quality_score": res.quality_score,
                    "correlation_id": correlation_id,
                },
            )
        )
        return res


class _NoLease:
    """Async no-op context manager for targets without capacity slots."""

    async def __aenter__(self) -> ResourceLease:
        return ResourceLease(resource="none")

    async def __aexit__(self, *exc_info: object) -> None:
        return None
