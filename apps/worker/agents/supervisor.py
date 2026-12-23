"""Nexus OS — Central Supervisor Agent backed by dynamic AgentRegistry (Steps 4.4 & 5.1)."""

from __future__ import annotations

import re

from apps.worker.graphs.state import (
    EvaluationVerdict,
    ExecutionPlan,
    IntentCategory,
    NexusState,
    PlanStep,
    RecoveryStrategy,
)
from apps.worker.orchestration.loops import evaluate_execution_outcome
from packages.agent_registry import AgentRegistry, build_default_registry


class SupervisorAgent:
    """Coordinates workflows, plans, delegation, evaluation, and escalation via AgentRegistry."""

    def __init__(self, *, registry: AgentRegistry | None = None) -> None:
        self.registry = registry or build_default_registry()

    def check_clarification_needed(self, state: NexusState) -> str | None:
        """Detect underspecified requests requiring a human clarification interrupt."""
        text = (state.user_request or "").strip()
        if state.human_input and state.human_input.get("answer"):
            return None
        if state.metadata.get("clarification_answer"):
            return None

        lowered = text.lower()
        words = lowered.split()
        if state.intent == IntentCategory.SOFTWARE_DEVELOPMENT.value and len(words) <= 4:
            return (
                "Which framework, language, or target module should I use for this "
                "software development task?"
            )
        if re.fullmatch(r"(build|create|fix|update|help|do)\s+(it|this|that|something|app)\.?", lowered):
            return "Please clarify the specific target, expected outcome, and constraints."
        if re.search(r"\b(replace|overwrite)\s+(the\s+)?existing\b", lowered) and not state.metadata.get(
            "replace_confirmed"
        ):
            return "Should I replace the existing implementation in place or create a separate branch?"
        return None

    def _default_agent(self, capability: str, fallback: str = "ceo_supervisor") -> str:
        found = self.registry.select_for_capabilities([capability], fallback_agent_id=fallback)
        if found is not None:
            return found.agent_id
        return fallback

    def select_workflow(self, state: NexusState) -> tuple[str, list[str], str]:
        """Dynamically select workflow type, specialist agent IDs from registry, and rationale."""
        workflow_type, agents = self.registry.select_workflow_agents(state.intent)
        reason = (
            f"Supervisor dynamically selected '{workflow_type}' workflow for intent "
            f"'{state.intent}' from AgentRegistry and assigned agents {agents}."
        )
        return workflow_type, list(agents), reason

    def create_execution_plan(self, state: NexusState) -> ExecutionPlan:
        """Generate a structured multi-step ExecutionPlan using registry-selected agents."""
        workflow_type = state.workflow_type
        agents = state.assigned_agents or [self._default_agent("ceo")]
        objective = state.user_request.strip()
        if answer := state.metadata.get("clarification_answer"):
            objective = f"{objective} (Clarification: {answer})"

        steps: list[PlanStep] = []
        if workflow_type == "software_factory":
            s1 = PlanStep(
                title="Analyze requirements and architecture",
                description="Inspect project context and break down implementation tasks.",
                agent_id=agents[0],
                tool_id="filesystem",
                action="list_dir",
                permission_level="read",
            )
            s2 = PlanStep(
                title="Implement requested changes",
                description="Create or update project files in the assigned workspace.",
                agent_id=agents[min(1, len(agents) - 1)],
                tool_id="filesystem",
                action="update_file",
                permission_level="workspace_write",
                depends_on=[s1.step_id],
            )
            s3 = PlanStep(
                title="Verify implementation and review",
                description="Run automated checks and evaluate outputs against success criteria.",
                agent_id=agents[-1],
                tool_id="terminal",
                action="exec",
                permission_level="workspace_write",
                depends_on=[s2.step_id],
            )
            steps = [s1, s2, s3]
            criteria = [
                "Requirements analyzed against workspace context",
                "Changes implemented cleanly",
                "Verification step passed without errors",
            ]
        elif workflow_type == "debugging_loop":
            s1 = PlanStep(
                title="Diagnose failure",
                description="Inspect logs, stack trace, and failing components.",
                agent_id=self._default_agent("debugging"),
                tool_id="filesystem",
                action="search_files",
                permission_level="read",
            )
            s2 = PlanStep(
                title="Apply targeted fix",
                description="Patch the diagnosed root cause.",
                agent_id=self._default_agent("backend"),
                tool_id="filesystem",
                action="update_file",
                permission_level="workspace_write",
                depends_on=[s1.step_id],
            )
            s3 = PlanStep(
                title="Re-run verification",
                description="Verify the bug is resolved with no regressions.",
                agent_id=self._default_agent("code_review"),
                tool_id="terminal",
                action="exec",
                permission_level="workspace_write",
                depends_on=[s2.step_id],
            )
            steps = [s1, s2, s3]
            criteria = ["Root cause identified", "Fix applied", "Regression check passed"]
        elif workflow_type == "sensitive_system_op":
            steps = [
                PlanStep(
                    title="Execute approved system operation",
                    description="Run sensitive command inside controlled environment after approval.",
                    agent_id=self._default_agent("devops"),
                    tool_id="terminal",
                    action="exec",
                    permission_level="sensitive",
                )
            ]
            criteria = ["Explicit human approval granted", "Operation completed safely"]
        elif workflow_type == "research_brief":
            steps = [
                PlanStep(
                    title="Gather and synthesize findings",
                    description="Research the topic using scoped context and available tools.",
                    agent_id=self._default_agent("research"),
                    tool_id="web_research",
                    action="search",
                    permission_level="read",
                )
            ]
            criteria = ["Relevant findings synthesized into a structured answer"]
        else:
            steps = [
                PlanStep(
                    title="Handle request",
                    description=f"Process '{workflow_type}' request with assigned specialist.",
                    agent_id=agents[0],
                    permission_level=str(state.intent_detail.get("required_permission", "read")),
                )
            ]
            criteria = ["User objective addressed"]

        return ExecutionPlan(
            workflow_type=workflow_type,
            objective=objective,
            success_criteria=criteria,
            steps=steps,
            version=int(state.execution_plan.get("version", 0)) + 1,
        )

    def adjust_plan(self, state: NexusState, strategy: RecoveryStrategy) -> ExecutionPlan:
        """Adjust an existing plan during recovery using registry fallback mappings."""
        current = (
            ExecutionPlan.model_validate(state.execution_plan)
            if state.execution_plan
            else self.create_execution_plan(state)
        )
        updated_steps: list[PlanStep] = []
        for step in current.steps:
            agent_id = step.agent_id
            if strategy == RecoveryStrategy.FALLBACK_AGENT:
                agent_def = self.registry.get(agent_id)
                if agent_def and agent_def.fallback_agent_id:
                    agent_id = agent_def.fallback_agent_id
                else:
                    agent_id = self._default_agent("planning")
            updated_steps.append(
                step.model_copy(
                    update={
                        "agent_id": agent_id,
                        "status": "pending",
                        "error": None,
                    }
                )
            )
        return current.model_copy(
            update={
                "steps": updated_steps,
                "version": current.version + 1,
            }
        )

    def evaluate(self, state: NexusState) -> EvaluationVerdict:
        """Evaluate execution results against objective success criteria."""
        return evaluate_execution_outcome(state)

    def decide_delegation(self, state: NexusState) -> tuple[str, str]:
        """Select the next primary specialist agent from the plan/registry with rationale."""
        steps = state.execution_plan.get("steps") or []
        for step in steps:
            if step.get("status") != "completed":
                agent_id = str(
                    step.get("agent_id")
                    or (state.assigned_agents or [self._default_agent("ceo")])[0]
                )
                title = str(step.get("title") or "next step")
                reason = (
                    f"Delegating step '{title}' to '{agent_id}' "
                    f"(permission={step.get('permission_level', 'read')}, "
                    f"iteration={state.loop_iteration})."
                )
                return agent_id, reason
        fallback = (state.assigned_agents or [self._default_agent("ceo")])[0]
        return fallback, f"Delegating synthesis to '{fallback}'."
