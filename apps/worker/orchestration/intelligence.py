"""Nexus OS — Unified Central Intelligence entrypoint (Phase 4 Step 4.1)."""

from __future__ import annotations

from typing import Any

from apps.worker.graphs.nexus_graph import (
    ApprovalCreator,
    EventCallback,
    ExecutionHandler,
    NexusOrchestrationGraph,
)
from apps.worker.graphs.state import IntentResult, NexusState, RequestSource
from apps.worker.orchestration.checkpointer import (
    CheckpointRecord,
    CheckpointStore,
    InMemoryCheckpointer,
)
from apps.worker.orchestration.context import ContextAssembler
from apps.worker.orchestration.hitl import HumanResumePayload
from apps.worker.orchestration.intent import IntentClassifier


class CentralIntelligence:
    """Single orchestration entrypoint for Chat, Voice, Mobile, Automation, and Internal calls."""

    def __init__(
        self,
        *,
        checkpointer: CheckpointStore | None = None,
        context_assembler: ContextAssembler | None = None,
        classifier: IntentClassifier | None = None,
        execution_handler: ExecutionHandler | None = None,
        event_callback: EventCallback | None = None,
        approval_creator: ApprovalCreator | None = None,
        use_langgraph: bool = True,
    ) -> None:
        self.checkpointer = checkpointer or InMemoryCheckpointer()
        self.classifier = classifier or IntentClassifier()
        self.context_assembler = context_assembler or ContextAssembler()
        self.graph = NexusOrchestrationGraph(
            classifier=self.classifier,
            context_assembler=self.context_assembler,
            checkpointer=self.checkpointer,
            execution_handler=execution_handler,
            event_callback=event_callback,
            approval_creator=approval_creator,
            use_langgraph=use_langgraph,
        )

    def classify_intent(self, text: str) -> IntentResult:
        return self.classifier.classify(text)

    async def process_request(
        self,
        user_request: str,
        *,
        source: str | RequestSource = RequestSource.CHAT,
        thread_id: str | None = None,
        conversation_id: str | None = None,
        project_id: str | None = None,
        user_id: str | None = None,
        max_iterations: int = 3,
        max_execution_seconds: int = 300,
        max_token_budget: int = 50000,
        metadata: dict[str, Any] | None = None,
        context: dict[str, Any] | None = None,
    ) -> NexusState:
        source_val = source.value if isinstance(source, RequestSource) else str(source)
        kwargs: dict[str, Any] = {
            "user_request": user_request,
            "source": source_val,
            "conversation_id": conversation_id,
            "project_id": project_id,
            "user_id": user_id,
            "max_iterations": max_iterations,
            "max_execution_seconds": max_execution_seconds,
            "max_token_budget": max_token_budget,
            "metadata": metadata or {},
            "context": context or {},
        }
        if thread_id:
            kwargs["thread_id"] = thread_id
        initial = NexusState(**kwargs)
        return await self.graph.run(initial)

    async def resume_thread(
        self,
        thread_id: str,
        resume_payload: HumanResumePayload,
    ) -> NexusState:
        return await self.graph.resume(thread_id, resume_payload)

    async def get_thread_state(self, thread_id: str) -> NexusState | None:
        ckpt = await self.checkpointer.get_latest_checkpoint(thread_id)
        if ckpt is None:
            return None
        return NexusState.from_graph_dict(ckpt.state)

    async def list_thread_checkpoints(
        self,
        thread_id: str,
        *,
        limit: int = 50,
    ) -> list[CheckpointRecord]:
        return await self.checkpointer.list_checkpoints(thread_id, limit=limit)
