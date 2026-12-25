"""Nexus OS — Unified Execution Manager (Improvements 1 & 2, Phase 6.5 Stages 1 & 3).

This is the single cross-system execution lifecycle owner. Target-specific
handlers (agent executor, model gateway, tool registry, sandbox manager, media
providers) remain responsible for domain logic; this manager owns policy,
atomic resource admission, durable execution identity, authoritative
evaluation persistence, events, cancellation, and status.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from packages.evaluations.dev_loop import DevEvaluationRecord, evaluate_execution
from packages.evaluations.evaluation_store import (
    EvaluationStore,
    SQLiteEvaluationStore,
    StoredEvaluation,
)
from packages.execution_runtime.event_handler import RuntimeEvent, RuntimeEventHandler
from packages.execution_runtime.execution_request import ExecutionRequest, ExecutionTarget
from packages.execution_runtime.execution_result import ExecutionResult
from packages.execution_runtime.execution_store import (
    DurableExecutionRecord,
    ExecutionStore,
    SQLiteExecutionStore,
)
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
        execution_store: ExecutionStore | None = None,
        evaluation_store: EvaluationStore | None = None,
        worker_id: str | None = None,
    ) -> None:
        self.policy_engine = policy_engine or PolicyEngine()
        self.resource_manager = resource_manager or ResourceManager()
        self.event_handler = event_handler or RuntimeEventHandler()
        self.execution_store: ExecutionStore = execution_store or SQLiteExecutionStore()
        self.evaluation_store: EvaluationStore = evaluation_store or SQLiteEvaluationStore()
        self.worker_id = worker_id
        self._handlers: dict[ExecutionTarget, TargetHandler] = {}
        self._active_executions: dict[str, asyncio.Task[Any]] = {}

    def close(self) -> None:
        """Close durable stores owned by this manager (safe to call more than once)."""
        for store in (self.execution_store, self.evaluation_store):
            close = getattr(store, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass

    def register_handler(self, target: ExecutionTarget, handler: TargetHandler) -> None:
        self._handlers[target] = handler

    def has_handler(self, target: ExecutionTarget) -> bool:
        return target in self._handlers

    def _correlation_id(self, request: ExecutionRequest) -> str:
        return request.context.trace_id or request.request_id

    def _new_execution_record(
        self, request: ExecutionRequest, correlation_id: str
    ) -> DurableExecutionRecord:
        record = DurableExecutionRecord(
            request_id=request.request_id,
            correlation_id=correlation_id,
            target=request.target.value,
            operation=request.operation,
            agent_id=request.context.agent_id,
            project_id=request.context.project_id,
            task_id=request.context.task_id,
            worker_id=self.worker_id,
            metadata={
                "owner_id": request.context.user_id,
                "timeout_seconds": request.timeout_seconds,
                "requested_provider": request.preferred_provider,
            },
        )
        self.execution_store.save(record)
        return record

    def _merge_result_metadata(
        self, res: ExecutionResult, execution_id: str
    ) -> ExecutionResult:
        metadata = dict(res.metadata)
        metadata.setdefault("execution_id", execution_id)
        if metadata == res.metadata:
            return res
        return res.model_copy(update={"metadata": metadata})

    def _complete(
        self,
        record: DurableExecutionRecord,
        res: ExecutionResult,
        eval_rec: DevEvaluationRecord | None,
        request: ExecutionRequest,
        correlation_id: str,
    ) -> tuple[DurableExecutionRecord, ExecutionResult]:
        now = datetime.now(UTC)
        updated = record.model_copy(
            update={
                "status": res.status,
                "evaluation_status": res.evaluation_status,
                "quality_score": res.quality_score,
                "recovery_required": res.recovery_required,
                "error": res.error,
                "completed_at": now,
                "updated_at": now,
            }
        )
        self.execution_store.save(updated)
        if eval_rec is not None:
            stored = StoredEvaluation(
                **eval_rec.model_dump(),
                execution_id=updated.execution_id,
                owner_id=request.context.user_id,
                correlation_id=correlation_id,
            )
            self.evaluation_store.save(stored)
            res = res.model_copy(
                update={
                    "metadata": {
                        **res.metadata,
                        "execution_id": updated.execution_id,
                        "evaluation_id": eval_rec.evaluation_id,
                    }
                }
            )
        res = self._merge_result_metadata(res, updated.execution_id)
        return updated, res

    async def _emit_terminal(
        self,
        request: ExecutionRequest,
        record: DurableExecutionRecord,
        res: ExecutionResult,
        correlation_id: str,
    ) -> None:
        await self.event_handler.emit(
            RuntimeEvent(
                event_type=f"execution.{res.status}",
                request_id=request.request_id,
                target=request.target.value,
                operation=request.operation,
                agent_id=request.context.agent_id,
                payload={
                    "execution_id": record.execution_id,
                    "duration_ms": res.duration_ms,
                    "error": res.error,
                    "evaluation_status": res.evaluation_status,
                    "quality_score": res.quality_score,
                    "correlation_id": correlation_id,
                },
            )
        )

    async def execute(self, request: ExecutionRequest) -> ExecutionResult:
        correlation_id = self._correlation_id(request)
        record = self._new_execution_record(request, correlation_id)
        current_task = asyncio.current_task()
        if current_task is not None:
            self._active_executions[record.execution_id] = current_task
        try:
            return await self._execute_record(request, record, correlation_id)
        except asyncio.CancelledError:
            latest = self.execution_store.get(record.execution_id) or record
            duration_ms = 0
            if latest.started_at is not None:
                duration_ms = max(
                    0, int((datetime.now(UTC) - latest.started_at).total_seconds() * 1000)
                )
            reason = latest.cancel_reason or "Execution cancelled."
            eval_rec: DevEvaluationRecord | None = None
            kwargs: dict[str, Any] = {}
            if latest.started_at is not None:
                eval_rec = evaluate_execution(
                    role=request.context.agent_id,
                    input_request=request.operation,
                    expected_result=request.expected_result
                    or f"Successful {request.operation}",
                    actual_result={"error": reason},
                    error=reason,
                )
                kwargs = _evaluation_fields(eval_rec)
            res = ExecutionResult(
                request_id=request.request_id,
                target=request.target.value,
                operation=request.operation,
                status="cancelled",
                error=reason,
                duration_ms=duration_ms,
                correlation_id=correlation_id,
                **kwargs,
            )
            _, res = self._complete(latest, res, eval_rec, request, correlation_id)
            await self._emit_terminal(request, latest, res, correlation_id)
            if latest.cancel_requested:
                return res
            raise
        finally:
            if self._active_executions.get(record.execution_id) is current_task:
                self._active_executions.pop(record.execution_id, None)

    async def _execute_record(
        self,
        request: ExecutionRequest,
        record: DurableExecutionRecord,
        correlation_id: str,
    ) -> ExecutionResult:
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
            record, res = self._complete(record, res, None, request, correlation_id)
            await self.event_handler.emit(
                RuntimeEvent(
                    event_type=f"execution.{status}",
                    request_id=request.request_id,
                    target=request.target.value,
                    operation=request.operation,
                    agent_id=request.context.agent_id,
                    payload={
                        "execution_id": record.execution_id,
                        "reason": policy.reason,
                        "correlation_id": correlation_id,
                    },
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
                metadata={"suggested_delay_seconds": admission.suggested_delay_seconds},
            )
            record, res = self._complete(record, res, None, request, correlation_id)
            await self.event_handler.emit(
                RuntimeEvent(
                    event_type="execution.throttled",
                    request_id=request.request_id,
                    target=request.target.value,
                    operation=request.operation,
                    agent_id=request.context.agent_id,
                    payload={
                        "execution_id": record.execution_id,
                        "reason": admission.reason,
                        "suggested_delay_seconds": admission.suggested_delay_seconds,
                        "correlation_id": correlation_id,
                    },
                )
            )
            return res

        handler = self._handlers.get(request.target)
        if handler is None:
            res = ExecutionResult(
                request_id=request.request_id,
                target=request.target.value,
                operation=request.operation,
                status="failed",
                error=f"No handler registered for target '{request.target.value}'.",
                evaluation_status="not_evaluated",
                correlation_id=correlation_id,
            )
            record, res = self._complete(record, res, None, request, correlation_id)
            await self._emit_terminal(request, record, res, correlation_id)
            return res

        is_model = request.target in (ExecutionTarget.MODEL, ExecutionTarget.AGENT)
        is_sandbox = request.target == ExecutionTarget.SANDBOX
        lease_cm = self._capacity_lease(request, is_model=is_model, is_sandbox=is_sandbox)

        try:
            async with lease_cm as _lease:
                return await self._run_with_lease(
                    request, record, handler, policy.decision, correlation_id
                )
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
            record, res = self._complete(record, res, None, request, correlation_id)
            await self.event_handler.emit(
                RuntimeEvent(
                    event_type="execution.throttled",
                    request_id=request.request_id,
                    target=request.target.value,
                    operation=request.operation,
                    agent_id=request.context.agent_id,
                    payload={
                        "execution_id": record.execution_id,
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
                agent_id=request.context.agent_id,
                timeout=timeout,
            )
        if is_sandbox:
            return self.resource_manager.sandbox_slot(
                project_id=request.context.project_id,
                agent_id=request.context.agent_id,
                timeout=timeout,
            )
        # Non-capacity targets still use an async context manager for uniform handling.
        return _NoLease()

    async def _run_with_lease(
        self,
        request: ExecutionRequest,
        record: DurableExecutionRecord,
        handler: TargetHandler,
        policy_decision: str,
        correlation_id: str,
    ) -> ExecutionResult:
        latest = self.execution_store.get(record.execution_id) or record
        if latest.cancel_requested:
            res = ExecutionResult(
                request_id=request.request_id,
                target=request.target.value,
                operation=request.operation,
                status="cancelled",
                error=latest.cancel_reason or "Execution cancelled before start.",
                evaluation_status="not_evaluated",
                correlation_id=correlation_id,
            )
            latest, res = self._complete(latest, res, None, request, correlation_id)
            await self._emit_terminal(request, latest, res, correlation_id)
            return res

        started_at = datetime.now(UTC)
        record = latest.model_copy(
            update={
                "status": "running",
                "started_at": started_at,
                "updated_at": started_at,
            }
        )
        self.execution_store.save(record)
        await self.event_handler.emit(
            RuntimeEvent(
                event_type="execution.started",
                request_id=request.request_id,
                target=request.target.value,
                operation=request.operation,
                agent_id=request.context.agent_id,
                payload={
                    "execution_id": record.execution_id,
                    "correlation_id": correlation_id,
                },
            )
        )
        start = time.monotonic()
        expected = request.expected_result or f"Successful {request.operation}"
        eval_rec: DevEvaluationRecord | None = None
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

        record, res = self._complete(record, res, eval_rec, request, correlation_id)
        await self.event_handler.emit(
            RuntimeEvent(
                event_type=f"execution.{res.status}",
                request_id=request.request_id,
                target=request.target.value,
                operation=request.operation,
                agent_id=request.context.agent_id,
                payload={
                    "execution_id": record.execution_id,
                    "duration_ms": res.duration_ms,
                    "error": res.error,
                    "evaluation_status": res.evaluation_status,
                    "quality_score": res.quality_score,
                    "correlation_id": correlation_id,
                },
            )
        )
        return res

    # ------------------------------------------------------------------ inspection

    def get_execution(self, execution_id: str) -> DurableExecutionRecord | None:
        return self.execution_store.get(execution_id)

    def get_execution_by_request(self, request_id: str) -> DurableExecutionRecord | None:
        return self.execution_store.get_by_request_id(request_id)

    def list_executions(
        self,
        *,
        status: str | None = None,
        correlation_id: str | None = None,
        project_id: str | None = None,
        limit: int | None = None,
    ) -> list[DurableExecutionRecord]:
        return self.execution_store.list_records(
            status=status,
            correlation_id=correlation_id,
            project_id=project_id,
            limit=limit,
        )

    def list_evaluations(
        self,
        *,
        execution_id: str | None = None,
        role: str | None = None,
        passed: bool | None = None,
        correlation_id: str | None = None,
        limit: int | None = None,
    ) -> list[StoredEvaluation]:
        return self.evaluation_store.list_evaluations(
            execution_id=execution_id,
            role=role,
            passed=passed,
            correlation_id=correlation_id,
            limit=limit,
        )

    # ------------------------------------------------------------------ cancellation / recovery

    def request_cancel(
        self, execution_id: str, *, reason: str | None = None
    ) -> DurableExecutionRecord | None:
        """Persist a cancellation request and propagate it to the active execution task."""
        updated = self.execution_store.request_cancel(execution_id, reason=reason)
        if updated is None:
            return None
        task = self._active_executions.get(execution_id)
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
        return updated

    def cancel_execution(
        self, execution_id: str, *, reason: str | None = None
    ) -> DurableExecutionRecord | None:
        return self.request_cancel(execution_id, reason=reason)

    def recover_stale_executions(
        self,
        *,
        stale_after_seconds: float = 0.0,
        now: datetime | None = None,
    ) -> list[DurableExecutionRecord]:
        """Mark abandoned active executions as failed with recovery required."""
        return self.execution_store.recover_stale(
            stale_after_seconds=stale_after_seconds, now=now
        )


class _NoLease:
    """Async no-op context manager for targets without capacity slots."""

    async def __aenter__(self) -> ResourceLease:
        return ResourceLease(resource="none")

    async def __aexit__(self, *exc_info: object) -> None:
        return None
