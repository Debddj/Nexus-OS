"""Voice session state and lifecycle tracking."""

from dataclasses import dataclass


@dataclass
class VoiceSession:
    session_id: str
    user_id: str = "local-owner"
    active: bool = True
