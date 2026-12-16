"""Nexus OS — Model Context Protocol (MCP) shared package."""

from dataclasses import dataclass, field


@dataclass
class MCPServerConfig:
    name: str
    transport: str = "stdio"
    command: str = ""
    args: list[str] = field(default_factory=list)
