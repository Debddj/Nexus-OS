"""Tool and sandbox execution runners for worker tasks."""

from dataclasses import dataclass


@dataclass
class ExecutionResult:
    success: bool
    output: str
    exit_code: int = 0
