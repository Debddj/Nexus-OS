"""Nexus OS — Central LangGraph orchestration graph (Phase 4 Step 4.5)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, TypedDict

from apps.worker.agents.supervisor import SupervisorAgent
from apps.worker.graphs.state import (
    EvaluationVerdict,
    NexusState,
    NodeHistoryEntry,
    RecoveryStrategy,
)
from apps.worker.orchestration.checkpointer import CheckpointStore, InMemoryCheckpointer
from apps.worker.orchestration.context import ContextAssembler
from apps.worker.orchestration.hitl import (
    HumanResumePayload,
    apply_human_resume,
    build_approval_interrupt,
    build_clarification_interrupt,
    build_escalation_interrupt,
)
from apps.worker.orchestration.intent import IntentClassifier
from apps.worker.orchestration.loops import LoopGuard

try:
    from langgraph.graph import END, START, StateGraph

    LANGGRAPH_AVAILABLE = True
except ImportError:  # pragma: no cover
    END = "__end__"
    START = "__start__"
    StateGraph = None  # type: ignore[assignment,misc]
    LANGGRAPH_AVAILABLE = False


class GraphEnvelope(TypedDict):
    """Thin LangGraph state container carrying validated NexusState JSON."""

    nexus: dict[str, Any]


EventCallback = Callable[[str, NexusState, dict[str, Any]], Awaitable[None]]
ExecutionHandler = Callable[[NexusState], Awaitable[dict[str, Any]]]
ApprovalCreator = Callable[[NexusState, str, str], Awaitable[str | None]]


async def _default_execution_handler(state: NexusState) -> dict[str, Any]:
    """Safe default step executor when no custom agent/model/tool runner is injected."""
    steps = state.execution_plan.get("steps") or []
    completed: list[dict[str, Any]] = []
    tool_invocations: list[dict[str, Any]] = []
    for step in steps:
        completed.append(
            {
                "step_id": step.get("step_id"),
                "title": step.get("title"),
                "agent_id": step.get("agent_id"),
                "status": "completed",
                "output_summary": f"Completed '{step.get('title')}' via {step.get('agent_id')}.",
            }
        )
        if step.get("tool_id"):
            tool_invocations.append(
                {
                    "tool_id": step.get("tool_id"),
                    "action": step.get("action") or "execute",
                    "agent_id": step.get("agent_id"),
                    "status": "completed",
                }
            )

    tokens_delta = max(25, len(state.user_request.split()) * 4)
    return {
        "completed_tasks": completed,
        "failed_tasks": [],
        "tool_invocations": tool_invocations,
        "artifacts": [],
        "tokens_used_delta": tokens_delta,
        "cost_usd_delta": round(tokens_delta * 0.000003, 6),
        "error": None,
        "summary": (
            f"Executed {len(completed)} step(s) in '{state.workflow_type}' workflow "
            f"for intent '{state.intent}'."
        ),
    }


class NexusOrchestrationGraph:
    """Central 13-node LangGraph workflow with persistent checkpoints, loops, and HITL."""

    def __init__(
        self,
        *,
        classifier: IntentClassifier | None = None,
        context_assembler: ContextAssembler | None = None,
        supervisor: SupervisorAgent | None = None,
        loop_guard: LoopGuard | None = None,
        checkpointer: CheckpointStore | None = None,
        execution_handler: ExecutionHandler | None = None,
        event_callback: EventCallback | None = None,
        approval_creator: ApprovalCreator | None = None,
        use_langgraph: bool = True,
    ) -> None:
        self.classifier = classifier or IntentClassifier()
        self.context_assembler = context_assembler or ContextAssembler()
        self.supervisor = supervisor or SupervisorAgent()
        self.loop_guard = loop_guard or LoopGuard()
        self.checkpointer = checkpointer or InMemoryCheckpointer()
        self.execution_handler = execution_handler or _default_execution_handler
        self.event_callback = event_callback
        self.approval_creator = approval_creator
        self._compiled_graph = (
            self._build_langgraph() if (use_langgraph and LANGGRAPH_AVAILABLE) else None
        )

    @property
    def engine_name(self) -> str:
        return "langgraph" if self._compiled_graph is not None else "builtin"

    async def _emit(
        self,
        event_type: str,
        state: NexusState,
        payload: dict[str, Any] | None = None,
    ) -> None:
        if self.event_callback is None:
            return
        await self.event_callback(event_type, state, payload or {})

    async def _checkpoint(
        self,
        state: NexusState,
        node_name: str,
        summary: str = "",
        *,
        interrupt_type: str | None = None,
        interrupt_payload: dict[str, Any] | None = None,
        status: str = "saved",
    ) -> NexusState:
        step_num = state.step_count + 1
        history = list(state.node_history)
        history.append(
            NodeHistoryEntry(
                node_name=node_name,
                step_number=step_num,
                summary=summary,
                agent_id=state.current_agent,
                error=state.error,
            ).model_dump(mode="json")
        )
        updated = state.model_copy(
            update={
                "active_node": node_name,
                "step_count": step_num,
                "node_history": history,
            }
        )
        await self.checkpointer.save_checkpoint(
            thread_id=updated.thread_id,
            node_name=node_name,
            step_number=step_num,
            state=updated,
            interrupt_type=interrupt_type,
            interrupt_payload=interrupt_payload,
            status=status,
        )
        await self.checkpointer.upsert_run(updated)
        await self._emit(
            "orchestration.node_entered",
            updated,
            {
                "thread_id": updated.thread_id,
                "workflow_type": updated.workflow_type,
                "active_node": node_name,
                "step_number": step_num,
                "summary": summary,
                "status": updated.status,
            },
        )
        return updated

    # ── Graph Nodes (Step 4.5) ────────────────────────────────────────────────
    async def node_request_intake(self, env: GraphEnvelope) -> GraphEnvelope:
        state = NexusState.from_graph_dict(env["nexus"])
        state = state.model_copy(update={"status": "running", "active_node": "request_intake"})
        state = await self._checkpoint(
            state,
            "request_intake",
            f"Received request from '{state.source}'.",
        )
        return {"nexus": state.to_graph_dict()}

    async def node_intent_classification(self, env: GraphEnvelope) -> GraphEnvelope:
        state = NexusState.from_graph_dict(env["nexus"])
        result = self.classifier.classify(state.user_request)
        approval_required = result.requires_approval and state.approval_status != "approved"
        approval_status = "pending" if approval_required else state.approval_status
        state = state.model_copy(
            update={
                "intent": result.category.value,
                "intent_detail": result.model_dump(mode="json"),
                "approval_required": approval_required,
                "approval_status": approval_status,
            }
        )
        state = await self._checkpoint(
            state,
            "intent_classification",
            result.rationale,
        )
        return {"nexus": state.to_graph_dict()}

    async def node_context_retrieval(self, env: GraphEnvelope) -> GraphEnvelope:
        state = NexusState.from_graph_dict(env["nexus"])
        assembled = await self.context_assembler.assemble(
            user_request=state.user_request,
            conversation_id=state.conversation_id,
            project_id=state.project_id,
            user_id=state.user_id,
            base_context=state.context or None,
        )
        state = state.model_copy(update={"context": assembled.model_dump(mode="json")})
        state = await self._checkpoint(
            state,
            "context_retrieval",
            f"Assembled scoped context ({assembled.item_counts}).",
        )
        return {"nexus": state.to_graph_dict()}

    async def node_requirement_analysis(self, env: GraphEnvelope) -> GraphEnvelope:
        state = NexusState.from_graph_dict(env["nexus"])
        question = self.supervisor.check_clarification_needed(state)
        if question:
            state = state.model_copy(
                update={
                    "clarification_required": True,
                    "clarification_question": question,
                }
            )
            summary = "Clarification required from user."
        else:
            state = state.model_copy(
                update={
                    "clarification_required": False,
                    "clarification_question": None,
                }
            )
            summary = "Requirements are clear; proceeding to workflow selection."
        state = await self._checkpoint(state, "requirement_analysis", summary)
        return {"nexus": state.to_graph_dict()}

    async def node_human_input(self, env: GraphEnvelope) -> GraphEnvelope:
        state = NexusState.from_graph_dict(env["nexus"])
        interrupt = build_clarification_interrupt(
            node_name="human_input",
            question=state.clarification_question or "Please clarify your request.",
        )
        state = state.model_copy(
            update={
                "status": "waiting_human_input",
                "pending_interrupt": interrupt.model_dump(mode="json"),
            }
        )
        state = await self._checkpoint(
            state,
            "human_input",
            interrupt.question,
            interrupt_type=interrupt.interrupt_type.value,
            interrupt_payload=interrupt.model_dump(mode="json"),
            status="interrupted",
        )
        await self._emit(
            "orchestration.interrupt",
            state,
            {
                "thread_id": state.thread_id,
                "interrupt": interrupt.model_dump(mode="json"),
            },
        )
        return {"nexus": state.to_graph_dict()}

    async def node_workflow_selection(self, env: GraphEnvelope) -> GraphEnvelope:
        state = NexusState.from_graph_dict(env["nexus"])
        workflow_type, agents, reason = self.supervisor.select_workflow(state)
        state = state.model_copy(
            update={
                "workflow_type": workflow_type,
                "assigned_agents": agents,
                "delegation_reason": reason,
            }
        )
        state = await self._checkpoint(state, "workflow_selection", reason)
        return {"nexus": state.to_graph_dict()}

    async def node_task_planning(self, env: GraphEnvelope) -> GraphEnvelope:
        state = NexusState.from_graph_dict(env["nexus"])
        plan = self.supervisor.create_execution_plan(state)
        active = [
            {"step_id": s.step_id, "title": s.title, "agent_id": s.agent_id, "status": "queued"}
            for s in plan.steps
        ]
        state = state.model_copy(
            update={
                "execution_plan": plan.model_dump(mode="json"),
                "active_tasks": active,
            }
        )
        state = await self._checkpoint(
            state,
            "task_planning",
            f"Created execution plan v{plan.version} with {len(plan.steps)} step(s).",
        )
        return {"nexus": state.to_graph_dict()}

    async def node_agent_delegation(self, env: GraphEnvelope) -> GraphEnvelope:
        state = NexusState.from_graph_dict(env["nexus"])
        agent_id, reason = self.supervisor.decide_delegation(state)
        state = state.model_copy(
            update={
                "current_agent": agent_id,
                "delegation_reason": reason,
            }
        )
        state = await self._checkpoint(state, "agent_delegation", reason)
        await self._emit(
            "orchestration.delegated",
            state,
            {
                "thread_id": state.thread_id,
                "agent_id": agent_id,
                "reason": reason,
                "workflow_type": state.workflow_type,
            },
        )
        return {"nexus": state.to_graph_dict()}

    async def node_execution(self, env: GraphEnvelope) -> GraphEnvelope:
        state = NexusState.from_graph_dict(env["nexus"])
        # Sensitive operations pause for explicit approval before executing side effects.
        if state.approval_required and state.approval_status != "approved":
            state = await self._checkpoint(
                state,
                "execution",
                "Deferred execution pending human approval.",
            )
            return {"nexus": state.to_graph_dict()}

        try:
            outcome = await self.execution_handler(state)
        except Exception as exc:
            outcome = {
                "completed_tasks": [],
                "failed_tasks": [
                    {
                        "title": "execution",
                        "agent_id": state.current_agent,
                        "error": str(exc),
                    }
                ],
                "error": str(exc),
                "summary": f"Execution failed: {exc}",
            }

        completed = list(outcome.get("completed_tasks") or [])
        failed = list(outcome.get("failed_tasks") or [])
        invocations = list(outcome.get("tool_invocations") or [])
        artifacts = list(outcome.get("artifacts") or [])
        tokens_delta = int(outcome.get("tokens_used_delta") or 0)
        cost_delta = float(outcome.get("cost_usd_delta") or 0.0)

        for inv in invocations:
            await self._emit(
                "orchestration.tool_invoked",
                state,
                {"thread_id": state.thread_id, "invocation": inv},
            )

        state = state.model_copy(
            update={
                "active_tasks": [],
                "completed_tasks": [*state.completed_tasks, *completed],
                "failed_tasks": failed,
                "tool_invocations": [*state.tool_invocations, *invocations],
                "artifacts": [*state.artifacts, *artifacts],
                "tokens_used": state.tokens_used + tokens_delta,
                "cost_usd": round(state.cost_usd + cost_delta, 6),
                "error": outcome.get("error"),
                "metadata": {
                    **state.metadata,
                    "last_execution_summary": outcome.get("summary", ""),
                },
            }
        )
        if state.error:
            await self._emit(
                "orchestration.error",
                state,
                {"thread_id": state.thread_id, "error": state.error},
            )
        state = await self._checkpoint(
            state,
            "execution",
            str(outcome.get("summary") or "Execution node finished."),
        )
        return {"nexus": state.to_graph_dict()}

    async def node_result_evaluation(self, env: GraphEnvelope) -> GraphEnvelope:
        state = NexusState.from_graph_dict(env["nexus"])
        if state.approval_required and state.approval_status == "pending":
            verdict = EvaluationVerdict(
                satisfied=False,
                score=0.0,
                summary="Sensitive operation requires human approval before execution.",
                missing_criteria=["human_approval"],
            )
        elif state.approval_status == "rejected":
            verdict = EvaluationVerdict(
                satisfied=False,
                score=0.0,
                summary="Operation was rejected by human reviewer.",
                missing_criteria=["human_approval"],
                failure_analysis="Human reviewer rejected the sensitive action.",
                recommended_strategy=RecoveryStrategy.ESCALATE,
            )
        else:
            verdict = self.supervisor.evaluate(state)

        state = state.model_copy(update={"evaluation": verdict.model_dump(mode="json")})
        state = await self._checkpoint(state, "result_evaluation", verdict.summary)
        return {"nexus": state.to_graph_dict()}

    async def node_recovery_loop(self, env: GraphEnvelope) -> GraphEnvelope:
        state = NexusState.from_graph_dict(env["nexus"])
        check = self.loop_guard.check(state)
        if check.escalate or not check.allow_continue:
            interrupt = build_escalation_interrupt(
                node_name="human_review",
                question=f"Execution could not complete automatically: {check.reason} How should I proceed?",
                reason=check.reason,
            )
            state = state.model_copy(
                update={
                    "recovery_strategy": RecoveryStrategy.ESCALATE.value,
                    "approval_required": True,
                    "approval_status": "pending",
                    "pending_interrupt": interrupt.model_dump(mode="json"),
                }
            )
            state = await self._checkpoint(state, "recovery_loop", check.reason)
            await self._emit(
                "orchestration.recovery",
                state,
                {
                    "thread_id": state.thread_id,
                    "strategy": check.strategy.value,
                    "escalate": True,
                    "reason": check.reason,
                },
            )
            return {"nexus": state.to_graph_dict()}

        adjusted_plan = self.supervisor.adjust_plan(state, check.strategy)
        state = state.model_copy(
            update={
                "loop_iteration": state.loop_iteration + 1,
                "recovery_strategy": check.strategy.value,
                "execution_plan": adjusted_plan.model_dump(mode="json"),
                "failed_tasks": [],
                "error": None,
            }
        )
        state = await self._checkpoint(
            state,
            "recovery_loop",
            f"Recovery iteration {state.loop_iteration}: {check.reason}",
        )
        await self._emit(
            "orchestration.recovery",
            state,
            {
                "thread_id": state.thread_id,
                "iteration": state.loop_iteration,
                "strategy": check.strategy.value,
                "escalate": False,
                "reason": check.reason,
            },
        )
        return {"nexus": state.to_graph_dict()}

    async def node_human_review(self, env: GraphEnvelope) -> GraphEnvelope:
        state = NexusState.from_graph_dict(env["nexus"])
        existing = state.pending_interrupt
        if existing:
            interrupt_payload = existing
            interrupt_type = str(existing.get("interrupt_type") or "approval")
            question = str(existing.get("question") or "Approval required.")
        else:
            approval_id = state.approval_id
            reason = (
                f"Sensitive '{state.intent}' operation requires explicit approval before execution."
            )
            if approval_id is None and self.approval_creator is not None:
                approval_id = await self.approval_creator(state, state.intent, reason)
            interrupt = build_approval_interrupt(
                node_name="human_review",
                question=f"May I proceed with: {state.user_request}?",
                approval_id=approval_id,
                reason=reason,
            )
            interrupt_payload = interrupt.model_dump(mode="json")
            interrupt_type = interrupt.interrupt_type.value
            question = interrupt.question
            state = state.model_copy(update={"approval_id": approval_id})

        state = state.model_copy(
            update={
                "status": "waiting_approval",
                "approval_required": True,
                "approval_status": "pending",
                "pending_interrupt": interrupt_payload,
            }
        )
        state = await self._checkpoint(
            state,
            "human_review",
            question,
            interrupt_type=interrupt_type,
            interrupt_payload=interrupt_payload,
            status="interrupted",
        )
        await self._emit(
            "orchestration.interrupt",
            state,
            {
                "thread_id": state.thread_id,
                "interrupt": interrupt_payload,
                "approval_id": state.approval_id,
            },
        )
        return {"nexus": state.to_graph_dict()}

    async def node_final_response(self, env: GraphEnvelope) -> GraphEnvelope:
        state = NexusState.from_graph_dict(env["nexus"])
        if state.approval_status == "rejected":
            final_status = "cancelled"
            response = "Workflow cancelled because human approval was denied."
        elif state.error or (state.evaluation and not state.evaluation.get("satisfied", True)):
            final_status = "failed"
            response = (
                f"Workflow '{state.workflow_type}' could not satisfy objective: "
                f"{state.error or state.evaluation.get('summary', 'unknown error')}"
            )
        else:
            final_status = "completed"
            summary = state.metadata.get("last_execution_summary") or state.evaluation.get(
                "summary", ""
            )
            response = (
                f"[{state.workflow_type}] {summary} "
                f"(completed {len(state.completed_tasks)} task(s), "
                f"iterations={state.loop_iteration})."
            ).strip()

        state = state.model_copy(
            update={
                "status": final_status,
                "final_response": response,
                "completed_at": datetime.now(UTC),
            }
        )
        state = await self._checkpoint(state, "final_response", f"Finished with status '{final_status}'.")
        await self._emit(
            "orchestration.completed",
            state,
            {
                "thread_id": state.thread_id,
                "status": final_status,
                "workflow_type": state.workflow_type,
                "final_response": response,
                "tokens_used": state.tokens_used,
                "cost_usd": state.cost_usd,
            },
        )
        return {"nexus": state.to_graph_dict()}

    # ── Conditional Routers ───────────────────────────────────────────────────
    @staticmethod
    def _route_after_requirements(env: GraphEnvelope) -> str:
        state = NexusState.from_graph_dict(env["nexus"])
        return "human_input" if state.clarification_required else "workflow_selection"

    @staticmethod
    def _route_after_evaluation(env: GraphEnvelope) -> str:
        state = NexusState.from_graph_dict(env["nexus"])
        if state.approval_required and state.approval_status == "pending":
            return "human_review"
        if state.approval_status == "rejected":
            return "final_response"
        if state.evaluation.get("satisfied", False):
            return "final_response"
        return "recovery_loop"

    @staticmethod
    def _route_after_recovery(env: GraphEnvelope) -> str:
        state = NexusState.from_graph_dict(env["nexus"])
        if state.recovery_strategy == RecoveryStrategy.ESCALATE.value:
            return "human_review"
        return "agent_delegation"

    def _build_langgraph(self):
        graph = StateGraph(GraphEnvelope)
        graph.add_node("request_intake", self.node_request_intake)
        graph.add_node("intent_classification", self.node_intent_classification)
        graph.add_node("context_retrieval", self.node_context_retrieval)
        graph.add_node("requirement_analysis", self.node_requirement_analysis)
        graph.add_node("human_input", self.node_human_input)
        graph.add_node("workflow_selection", self.node_workflow_selection)
        graph.add_node("task_planning", self.node_task_planning)
        graph.add_node("agent_delegation", self.node_agent_delegation)
        graph.add_node("execution", self.node_execution)
        graph.add_node("result_evaluation", self.node_result_evaluation)
        graph.add_node("recovery_loop", self.node_recovery_loop)
        graph.add_node("human_review", self.node_human_review)
        graph.add_node("final_response", self.node_final_response)

        graph.add_edge(START, "request_intake")
        graph.add_edge("request_intake", "intent_classification")
        graph.add_edge("intent_classification", "context_retrieval")
        graph.add_edge("context_retrieval", "requirement_analysis")
        graph.add_conditional_edges(
            "requirement_analysis",
            self._route_after_requirements,
            {"human_input": "human_input", "workflow_selection": "workflow_selection"},
        )
        graph.add_edge("human_input", END)
        graph.add_edge("workflow_selection", "task_planning")
        graph.add_edge("task_planning", "agent_delegation")
        graph.add_edge("agent_delegation", "execution")
        graph.add_edge("execution", "result_evaluation")
        graph.add_conditional_edges(
            "result_evaluation",
            self._route_after_evaluation,
            {
                "human_review": "human_review",
                "recovery_loop": "recovery_loop",
                "final_response": "final_response",
            },
        )
        graph.add_conditional_edges(
            "recovery_loop",
            self._route_after_recovery,
            {"human_review": "human_review", "agent_delegation": "agent_delegation"},
        )
        graph.add_edge("human_review", END)
        graph.add_edge("final_response", END)
        return graph.compile()

    async def _run_from_node(self, state: NexusState, start_node: str) -> NexusState:
        """Deterministic fallback runner used for resume jumps or when LangGraph is unavailable."""
        env: GraphEnvelope = {"nexus": state.to_graph_dict()}
        node = start_node
        max_hops = 64
        for _ in range(max_hops):
            if node == END:
                break
            fn = getattr(self, f"node_{node}")
            env = await fn(env)
            if node == "requirement_analysis":
                node = self._route_after_requirements(env)
            elif node == "request_intake":
                node = "intent_classification"
            elif node == "intent_classification":
                node = "context_retrieval"
            elif node == "context_retrieval":
                node = "requirement_analysis"
            elif node == "workflow_selection":
                node = "task_planning"
            elif node == "task_planning":
                node = "agent_delegation"
            elif node == "agent_delegation":
                node = "execution"
            elif node == "execution":
                node = "result_evaluation"
            elif node == "result_evaluation":
                node = self._route_after_evaluation(env)
            elif node == "recovery_loop":
                node = self._route_after_recovery(env)
            else:
                node = END
        return NexusState.from_graph_dict(env["nexus"])

    async def run(self, initial_state: NexusState) -> NexusState:
        """Execute the full orchestration graph from START."""
        await self._emit(
            "orchestration.started",
            initial_state,
            {
                "thread_id": initial_state.thread_id,
                "source": initial_state.source,
                "user_request": initial_state.user_request,
            },
        )
        if self._compiled_graph is not None:
            result = await self._compiled_graph.ainvoke({"nexus": initial_state.to_graph_dict()})
            return NexusState.from_graph_dict(result["nexus"])
        return await self._run_from_node(initial_state, "request_intake")

    async def resume(self, thread_id: str, resume_payload: HumanResumePayload) -> NexusState:
        """Resume a paused HITL thread from its latest persisted checkpoint."""
        latest = await self.checkpointer.get_latest_checkpoint(thread_id)
        if latest is None:
            raise ValueError(f"No checkpoint found for thread_id='{thread_id}'.")

        paused_state = NexusState.from_graph_dict(latest.state)
        if paused_state.status not in ("waiting_human_input", "waiting_approval"):
            raise ValueError(
                f"Thread '{thread_id}' is in status '{paused_state.status}', not awaiting resume."
            )

        resumed_state = apply_human_resume(paused_state, resume_payload)
        resumed_step = resumed_state.step_count + 1
        resumed_state = resumed_state.model_copy(update={"step_count": resumed_step})
        await self.checkpointer.save_checkpoint(
            thread_id=thread_id,
            node_name=latest.node_name,
            step_number=resumed_step,
            state=resumed_state,
            parent_checkpoint_id=latest.checkpoint_id,
            status="resumed",
        )
        await self.checkpointer.upsert_run(resumed_state)
        await self._emit(
            "orchestration.resumed",
            resumed_state,
            {
                "thread_id": thread_id,
                "from_node": latest.node_name,
                "response_type": resume_payload.response_type,
                "approval_status": resumed_state.approval_status,
            },
        )

        if paused_state.status == "waiting_human_input":
            return await self._run_from_node(resumed_state, "workflow_selection")
        if resumed_state.approval_status == "rejected":
            return await self._run_from_node(resumed_state, "result_evaluation")
        return await self._run_from_node(resumed_state, "agent_delegation")
