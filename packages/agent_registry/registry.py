"""Nexus OS — Dynamic Agent Registry implementation (Phase 5 Step 5.1)."""

from __future__ import annotations

from collections.abc import Iterable

from .models import AgentCategory, AgentDefinition, AgentEntry

_PERMISSION_RANK = {"read": 1, "workspace_write": 2, "sensitive": 3}


class AgentRegistry:
    """Registry holding all available Nexus OS agents for dynamic Supervisor selection."""

    def __init__(self, agents: Iterable[AgentDefinition] | None = None) -> None:
        self._agents: dict[str, AgentDefinition] = {}
        self._legacy: dict[str, AgentEntry] = {}
        if agents:
            for agent in agents:
                self.register(agent)

    def register(self, entry: AgentDefinition | AgentEntry) -> None:
        if isinstance(entry, AgentEntry):
            self._legacy[entry.id] = entry
            self._agents[entry.id] = AgentDefinition(
                agent_id=entry.id,
                name=entry.name,
                description=f"{entry.role} agent",
                role=entry.role,
                category=AgentCategory.DEVELOPMENT,
                system_instructions=f"Act as {entry.name} ({entry.role}).",
                available_tools=list(entry.tools),
                permissions=["read"],
            )
            return
        self._agents[entry.agent_id] = entry

    def unregister(self, agent_id: str) -> bool:
        self._legacy.pop(agent_id, None)
        return self._agents.pop(agent_id, None) is not None

    def get(self, agent_id: str) -> AgentDefinition | None:
        return self._agents.get(agent_id)

    def list_all(self, *, enabled_only: bool = False) -> list[AgentDefinition]:
        items = list(self._agents.values())
        if enabled_only:
            items = [a for a in items if a.enabled]
        return items

    def list_by_category(
        self,
        category: AgentCategory | str,
        *,
        enabled_only: bool = True,
    ) -> list[AgentDefinition]:
        target = category.value if isinstance(category, AgentCategory) else str(category)
        return [
            a
            for a in self.list_all(enabled_only=enabled_only)
            if a.category.value == target
        ]

    def list_by_capability(
        self,
        capability: str,
        *,
        enabled_only: bool = True,
    ) -> list[AgentDefinition]:
        cap = capability.lower().strip()
        return [
            a
            for a in self.list_all(enabled_only=enabled_only)
            if cap in [c.lower() for c in a.capabilities]
            or cap in a.role.lower()
            or cap in a.agent_id.lower()
        ]

    def select_for_capabilities(
        self,
        required_capabilities: list[str],
        *,
        category: AgentCategory | None = None,
        fallback_agent_id: str = "ceo_supervisor",
    ) -> AgentDefinition | None:
        """Dynamically select the best-matching enabled agent for requested capabilities."""
        candidates = (
            self.list_by_category(category, enabled_only=True)
            if category is not None
            else self.list_all(enabled_only=True)
        )
        req = {c.lower().strip() for c in required_capabilities if c.strip()}
        best: AgentDefinition | None = None
        best_score = -1
        for agent in candidates:
            caps = {c.lower() for c in agent.capabilities}
            score = len(req & caps)
            if score > best_score and score > 0:
                best_score = score
                best = agent
        if best is not None:
            return best
        return self.get(fallback_agent_id) or (candidates[0] if candidates else None)

    def has_tool_access(self, agent_id: str, tool_id: str) -> bool:
        agent = self.get(agent_id)
        if agent is None or not agent.enabled:
            return False
        return tool_id in agent.available_tools

    def has_permission(self, agent_id: str, required_level: str) -> bool:
        agent = self.get(agent_id)
        if agent is None or not agent.enabled:
            return False
        req_rank = _PERMISSION_RANK.get(required_level, 99)
        max_rank = max((_PERMISSION_RANK.get(p, 0) for p in agent.permissions), default=0)
        return max_rank >= req_rank

    def select_workflow_agents(self, intent: str) -> tuple[str, list[str]]:
        """Resolve workflow type and ordered specialist agent IDs dynamically from registry."""
        intent_map: dict[str, tuple[str, list[str]]] = {
            "CHAT": ("conversational", ["ceo"]),
            "SOFTWARE_DEVELOPMENT": ("software_factory", ["planning", "backend", "code_review"]),
            "DEBUGGING": ("debugging_loop", ["debugging", "backend", "code_review"]),
            "RESEARCH": ("research_brief", ["research"]),
            "CONTENT_GENERATION": ("content_pipeline", ["planning", "research"]),
            "AUTOMATION": ("automation_setup", ["planning", "devops"]),
            "FILE_OPERATION": ("workspace_file_ops", ["backend"]),
            "SYSTEM_CONTROL": ("sensitive_system_op", ["devops"]),
            "PROJECT_MANAGEMENT": ("project_coordination", ["planning"]),
        }
        workflow_type, caps = intent_map.get(intent, ("conversational", ["ceo"]))
        selected: list[str] = []
        for cap in caps:
            match = self.select_for_capabilities([cap])
            if match and match.agent_id not in selected:
                selected.append(match.agent_id)
        if not selected:
            all_enabled = self.list_all(enabled_only=True)
            if all_enabled:
                selected.append(all_enabled[0].agent_id)
        return workflow_type, selected

    def to_summary_list(self) -> list[dict]:
        return [a.model_dump(mode="json") for a in self.list_all()]
