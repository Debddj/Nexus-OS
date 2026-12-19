"""Nexus OS — Central Supervisor Agent coordinating workflow & delegation (Step 4.4)."""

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

_WORKFLOW_MAP: dict[str, tuple[str, list[str]]] = {
    IntentCategory.CHAT.value: ("conversational", ["ceo"]),
    IntentCategory.SOFTWARE_DEVELOPMENT.value: (
        "software_factory",
        ["planner", "coder", "reviewer"],
    ),
    IntentCategory.DEBUGGING.value: ("debugging_loop", ["debugger", "coder", "reviewer"]),
    IntentCategory.RESEARCH.value: ("research_brief", ["researcher"]),
    IntentCategory.CONTENT_GENERATION.value: ("content_pipeline", ["planner", "researcher"]),
    IntentCategory.AUTOMATION.value: ("automation_setup", ["planner", "terminal-agent"]),
    IntentCategory.FILE_OPERATION.value: ("workspace_file_ops", ["coder"]),
    IntentCategory.SYSTEM_CONTROL.value: ("sensitive_system_op", ["terminal-agent"]),
    IntentCategory.PROJECT_MANAGEMENT.value: ("project_coordination", ["planner"]),
}

_FALLBACK_AGENT_MAP: dict[str, str] = {
    "coder": "debugger",
    "debugger": "coder",
    "researcher": "planner",
    "terminal-agent": "coder",
    "planner": "ceo",
    "reviewer": "coder",
    "ceo": "planner",
}


class SupervisorAgent:
    """Coordinates workflows, plans, delegation, evaluation, and escalation (never executes tools)."""

    def check_clarification_needed(self, state: NexusState) -> str | None:
        """Detect underspecified requests requiring a human clarification interrupt."""
        text = (state.user_request or "").strip()
        if state.human_input and state.human_input.get("answer"):
            return None
        if state.metadata.get("clarification_answer"):
            return None

        lowered = text.lower()
        # Explicitly vague build/deploy requests lacking target/framework/scope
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

    def select_workflow(self, state: NexusState) -> tuple[str, list[str], str]:
        """Choose the workflow type, specialist agents, and rationale."""
        workflow_type, agents = _WORKFLOW_MAP.get(state.intent, ("conversational", ["ceo"]))
        reason = (
            f"Supervisor selected '{workflow_type}' workflow for intent '{state.intent}' "
            f"and assigned agents {agents}."
        )
        return workflow_type, list(agents), reason

    def create_execution_plan(self, state: NexusState) -> ExecutionPlan:
        """Generate a structured multi-step ExecutionPlan without preformatting prompts."""
        workflow_type = state.workflow_type
        agents = state.assigned_agents or ["ceo"]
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
                agent_id="debugger",
                tool_id="filesystem",
                action="search_files",
                permission_level="read",
            )
            s2 = PlanStep(
                title="Apply targeted fix",
                description="Patch the diagnosed root cause.",
                agent_id="coder",
                tool_id="filesystem",
                action="update_file",
                permission_level="workspace_write",
                depends_on=[s1.step_id],
            )
            s3 = PlanStep(
                title="Re-run verification",
                description="Verify the bug is resolved with no regressions.",
                agent_id="reviewer",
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
                    agent_id="terminal-agent",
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
                    agent_id="researcher",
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
        """Adjust an existing plan during a decision loop recovery iteration."""
        current = (
            ExecutionPlan.model_validate(state.execution_plan)
            if state.execution_plan
            else self.create_execution_plan(state)
        )
        updated_steps: list[PlanStep] = []
        for step in current.steps:
            agent_id = step.agent_id
            if strategy == RecoveryStrategy.FALLBACK_AGENT:
                agent_id = _FALLBACK_AGENT_MAP.get(agent_id, "planner")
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
        """Select the next primary specialist agent and explain the delegation rationale."""
        steps = state.execution_plan.get("steps") or []
        for step in steps:
            if step.get("status") != "completed":
                agent_id = str(step.get("agent_id") or (state.assigned_agents or ["ceo"])[0])
                title = str(step.get("title") or "next step")
                reason = (
                    f"Delegating step '{title}' to '{agent_id}' "
                    f"(permission={step.get('permission_level', 'read')}, "
                    f"iteration={state.loop_iteration})."
                )
                return agent_id, reason
        fallback = (state.assigned_agents or ["ceo"])[0]
        return fallback, f"Delegating synthesis to '{fallback}'."
