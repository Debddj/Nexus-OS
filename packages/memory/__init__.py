"""Nexus OS — Memory shared package (episodic, semantic, graph)."""

from dataclasses import dataclass, field


@dataclass
class MemoryRecord:
    id: str
    content: str
    memory_type: str = "semantic"
    metadata: dict = field(default_factory=dict)
