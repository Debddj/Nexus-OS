"""Barge-in and turn-taking interruption detection."""

from dataclasses import dataclass


@dataclass
class InterruptionSignal:
    triggered: bool = False
    reason: str = ""
