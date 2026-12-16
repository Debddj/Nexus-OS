"""Nexus OS — Agent & model evaluations shared package."""

from dataclasses import dataclass


@dataclass
class EvalCase:
    case_id: str
    prompt: str
    expected: str = ""
