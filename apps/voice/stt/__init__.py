"""Speech-to-Text (STT) provider interfaces."""

from dataclasses import dataclass


@dataclass
class TranscriptSegment:
    text: str
    is_final: bool = True
    confidence: float = 1.0
