"""Nexus OS — Dynamic agent loading and model selection factory (Phase 5.5 Stage 1)."""

from __future__ import annotations

from dataclasses import dataclass

from packages.agent_registry import AgentDefinition, AgentRegistry, build_default_registry
from packages.model_registry import ModelRouter, RoutingConstraints


@dataclass
class ResolvedAgent:
    """Loaded AgentDefinition paired with its selected model and authorized tools."""

    definition: AgentDefinition
    selected_model: str
    authorized_tools: list[str]
    routing_reason: str


class AgentFactory:
    """Loads agents dynamically from AgentRegistry and selects models via ModelRouter."""

    def __init__(
        self,
        *,
        registry: AgentRegistry | None = None,
        model_router: ModelRouter | None = None,
    ) -> None:
        self.registry = registry or build_default_registry()
        self.model_router = model_router

    def load(
        self,
        agent_id: str,
        *,
        model_override: str | None = None,
        requested_tools: list[str] | None = None,
        constraints: RoutingConstraints | None = None,
    ) -> ResolvedAgent:
        definition = self.registry.get(agent_id)
        if definition is None:
            raise KeyError(f"Agent '{agent_id}' is not registered in AgentRegistry.")
        if not definition.enabled:
            raise ValueError(f"Agent '{agent_id}' is disabled in AgentRegistry.")

        # Restrict requested tools strictly to the agent's authorized tool list
        if requested_tools is None:
            authorized = list(definition.available_tools)
        else:
            authorized = [t for t in requested_tools if t in definition.available_tools]

        selected_model = model_override or definition.default_model
        reason = "agent_default_model" if not model_override else "explicit_override"

        if not model_override and self.model_router is not None:
            try:
                decision = self.model_router.route(
                    task=f"{definition.role}: {definition.description}",
                    constraints=constraints,
                )
                selected_model = decision.selected_model_id
                reason = f"model_router:{decision.reason}"
            except Exception:
                reason = "agent_default_model_router_fallback"

        return ResolvedAgent(
            definition=definition,
            selected_model=selected_model,
            authorized_tools=authorized,
            routing_reason=reason,
        )
