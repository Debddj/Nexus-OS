"""Nexus OS — Sandbox execution shared package."""

from dataclasses import dataclass


@dataclass
class SandboxPolicy:
    timeout_seconds: int = 30
    network_enabled: bool = False
    working_dir: str = "/workspace"
