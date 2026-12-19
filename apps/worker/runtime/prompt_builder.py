"""Nexus OS — Structured prompt assembly (Phase 5.5 Stage 1)."""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel

from apps.worker.runtime.agent_context import AgentRuntimeContext
from packages.agent_registry import AgentDefinition
from packages.provider_adapters import ChatMessage


class PromptBuilder:
    """Assembles clean system/user ChatMessages from AgentDefinition and scoped context."""

    def build_messages(
        self,
        agent: AgentDefinition,
        ctx: AgentRuntimeContext,
        *,
        output_model: type[BaseModel] | None = None,
        extra_instruction: str | None = None,
    ) -> tuple[str, list[ChatMessage]]:
        criteria = "\n".join(f"- {c}" for c in agent.evaluation_criteria)
        tools_str = ", ".join(ctx.available_tools or agent.available_tools) or "none"

        system_parts = [
            f"You are {agent.name} ({agent.role}).",
            agent.system_instructions,
            f"Authorized tools: {tools_str}",
            f"Permission ceiling: {ctx.permission_ceiling}",
        ]
        if criteria:
            system_parts.append(f"Evaluation criteria:\n{criteria}")
        if output_model is not None:
            schema_json = json.dumps(output_model.model_json_schema(), separators=(",", ":"))
            system_parts.append(
                "Respond ONLY with a valid JSON object conforming strictly to this schema:\n"
                f"{schema_json}"
            )
        system_prompt = "\n\n".join(system_parts)

        user_sections: list[str] = [f"Objective:\n{ctx.objective}"]
        if ctx.project_name:
            user_sections.append(f"Project: {ctx.project_name}")
        if ctx.repository_summary:
            user_sections.append(
                "Repository Summary:\n"
                + json.dumps(ctx.repository_summary, indent=2)[:2500]
            )
        if ctx.relevant_files:
            snippets = []
            for item in ctx.relevant_files[:8]:
                path = item.get("path", "unknown")
                content = str(item.get("content", ""))[:800]
                snippets.append(f"### {path}\n{content}")
            user_sections.append("Relevant Code:\n" + "\n\n".join(snippets))
        if ctx.prior_outputs:
            user_sections.append(
                "Prior Stage Outputs:\n"
                + json.dumps(ctx.prior_outputs, indent=2, default=str)[:2000]
            )
        if extra_instruction:
            user_sections.append(f"Correction / Additional Instruction:\n{extra_instruction}")

        messages: list[ChatMessage] = [
            ChatMessage(role="system", content=system_prompt),
            ChatMessage(role="user", content="\n\n".join(user_sections)),
        ]
        return system_prompt, messages


def summarize_output_for_prompt(data: Any, *, max_chars: int = 1200) -> str:
    if isinstance(data, BaseModel):
        return json.dumps(data.model_dump(mode="json"))[:max_chars]
    if isinstance(data, (dict, list)):
        return json.dumps(data, default=str)[:max_chars]
    return str(data)[:max_chars]
