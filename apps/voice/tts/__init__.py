"""Text-to-Speech (TTS) synthesis interfaces."""

from dataclasses import dataclass


@dataclass
class SpeechChunk:
    audio_bytes: bytes
    sample_rate: int = 24000
    format: str = "pcm_16"
