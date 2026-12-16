"""Nexus OS — Agent Registry shared package."""

from dataclasses import dataclass, field


@dataclass
class AgentEntry:
    id: str
    name: str
    role: str
    tools: list[str] = field(default_factory=list)


class AgentRegistry:
    """In-memory registry for agent definitions."""

    def __init__(self) -> None:
        self._agents: dict[str, AgentEntry] = {}

    def register(self, entry: AgentEntry) -> None:
        self._agents[entry.id] = entry

    def get(self, agent_id: str) -> AgentEntry | None:
        return self._agents.get(agent_id)

    def list_all(self) -> list[AgentEntry]:
        return list(self._agents.values())
