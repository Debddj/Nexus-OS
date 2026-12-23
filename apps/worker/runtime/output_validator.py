"""Nexus OS — Structured output extraction and validation (Phase 5.5 Stage 1)."""

from __future__ import annotations

import json
import re
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)

_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


class ValidationOutcome(BaseModel, Generic[T]):
    """Result of validating raw LLM output against a Pydantic schema."""

    model_config = {"arbitrary_types_allowed": True}

    valid: bool
    parsed: Any = None
    raw_text: str = ""
    error_message: str | None = None


def extract_json_object(raw_text: str) -> str:
    """Extract a JSON object from plain text or fenced markdown blocks."""
    text = (raw_text or "").strip()
    fence = _FENCE_RE.search(text)
    if fence:
        return fence.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


class OutputValidator:
    """Validates raw model text against target Pydantic models with clear error feedback."""

    def validate(
        self,
        raw_text: str,
        output_model: type[T] | None = None,
    ) -> ValidationOutcome[T]:
        if output_model is None:
            return ValidationOutcome(valid=True, parsed=raw_text, raw_text=raw_text)

        candidate = extract_json_object(raw_text)
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError as exc:
            return ValidationOutcome(
                valid=False,
                raw_text=raw_text,
                error_message=f"Invalid JSON output: {exc.msg} at line {exc.lineno} col {exc.colno}.",
            )

        try:
            parsed = output_model.model_validate(data)
            return ValidationOutcome(valid=True, parsed=parsed, raw_text=raw_text)
        except ValidationError as exc:
            return ValidationOutcome(
                valid=False,
                raw_text=raw_text,
                error_message=f"Schema validation failed: {exc.error_count()} error(s) — {exc.errors()[:3]}",
            )
