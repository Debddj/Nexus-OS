"""Nexus OS — Voice Agent Entry Point."""

from .sessions import VoiceSession
from .stt import TranscriptSegment
from .interruption import InterruptionSignal


class VoiceAgent:
    """Coordinates STT, agent reasoning, TTS playback, and barge-in handling."""

    def __init__(self, model_id: str = "claude-sonnet-4") -> None:
        self.model_id = model_id

    def create_session(self, session_id: str, user_id: str = "local-owner") -> VoiceSession:
        return VoiceSession(session_id=session_id, user_id=user_id)

    def handle_transcript(self, segment: TranscriptSegment) -> dict:
        return {
            "model_id": self.model_id,
            "received_text": segment.text,
            "is_final": segment.is_final,
        }

    def handle_interruption(self, reason: str = "user_speech") -> InterruptionSignal:
        return InterruptionSignal(triggered=True, reason=reason)
