"""Memory classification and extraction from conversations, tasks, and projects."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from difflib import SequenceMatcher
from typing import Any

from .models import MemoryCandidate, normalize_memory_type

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_BULLET_PREFIX_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s*")
_FILE_RE = re.compile(
    r"\b[\w./-]+\.(?:py|ts|tsx|js|jsx|go|rs|java|kt|sql|md|json|ya?ml|toml|css|html)\b",
    re.I,
)
_ENDPOINT_RE = re.compile(r"\b(?:GET|POST|PUT|PATCH|DELETE)\s+/[\w{}./:-]+", re.I)

_PERSONAL_CUES = (
    "i prefer",
    "i like",
    "i love",
    "i hate",
    "i dislike",
    "i always",
    "i never",
    "i usually",
    "i tend to",
    "i use",
    "i am using",
    "i'm using",
    "my favorite",
    "my favourite",
    "my name is",
    "call me",
    "my timezone",
    "my role",
    "my preference",
    "my preferences",
    "i work as",
    "i want",
    "i don't want",
    "remember my",
)
_PROCEDURAL_CUES = (
    "steps:",
    "workflow:",
    "procedure:",
    "runbook",
    "playbook",
    "how to",
    "always run",
    "first run",
    "then run",
    "command sequence",
)
_PROJECT_CUES = (
    "project",
    "architecture",
    "design decision",
    "we decided",
    "we chose",
    "tech stack",
    "stack",
    "repository",
    "database schema",
    "api contract",
    "endpoint",
    "route",
    "migration",
    "deployment",
    "milestone",
    "phase",
    "component",
    "service",
    "framework",
    "library",
)
_EPISODIC_CUES = (
    "yesterday",
    "last time",
    "last week",
    "earlier",
    "previously",
    "we discussed",
    "we built",
    "we fixed",
    "we ran",
    "we hit",
    "we encountered",
    "we resolved",
    "today we",
    "in the last session",
    "remember when",
)
_ERROR_CUES = (
    "error",
    "failed",
    "failure",
    "bug",
    "crash",
    "exception",
    "timeout",
    "broke",
    "blocked",
    "known problem",
    "issue",
)
_EXPLICIT_REMEMBER_RE = re.compile(
    r"\b(?:remember|note)\s+(?:that\s+)?(.{4,500})$", re.I
)
_DECISION_RE = re.compile(
    r"\b(?:we|i)\s+(?:have\s+)?(?:decided|decide|chose|choose|agreed)\s+(?:to\s+|on\s+|that\s+)?(.{3,400})",
    re.I,
)


def split_sentences(text: str) -> list[str]:
    """Split a message into clean non-empty sentences."""
    cleaned = _BULLET_PREFIX_RE.sub("", (text or "").strip())
    parts: list[str] = []
    for chunk in _SENTENCE_SPLIT_RE.split(cleaned):
        candidate = " ".join(chunk.strip().split())
        if candidate:
            parts.append(candidate)
    return parts


def _has_any(text: str, cues: Sequence[str]) -> bool:
    lowered = text.lower()
    return any(cue in lowered for cue in cues)


def detect_project_memory_kind(content: str, *, hint: str | None = None) -> str:
    """Map project-related text to one of the required project memory facets."""
    if hint:
        normalized = hint.strip().lower().replace("-", "_").replace(" ", "_")
        aliases = {
            "design_decisions": "design_decision",
            "decisions": "design_decision",
            "decision": "design_decision",
            "important_files": "important_file",
            "files": "important_file",
            "api": "api_contract",
            "api_contracts": "api_contract",
            "known_problems": "known_problem",
            "problems": "known_problem",
            "previous_errors": "previous_error",
            "errors": "previous_error",
            "development_progress": "development_progress",
            "progress": "development_progress",
            "technology": "tech_stack",
            "tech": "tech_stack",
            "architecture_map": "architecture",
        }
        return aliases.get(normalized, normalized)
    lowered = content.lower()
    if _ENDPOINT_RE.search(content) or any(
        cue in lowered for cue in ("api contract", "endpoint", "route", "request/response")
    ):
        return "api_contract"
    if _FILE_RE.search(content) or "important file" in lowered:
        return "important_file"
    if any(cue in lowered for cue in ("failed", "error", "exception", "crash", "timeout")):
        return "previous_error"
    if any(cue in lowered for cue in ("known issue", "known problem", "limitation", "blocker", "bug")):
        return "known_problem"
    if any(
        cue in lowered
        for cue in ("decided", "chose", "agreed", "design decision", "trade-off", "tradeoff")
    ):
        return "design_decision"
    if any(
        cue in lowered
        for cue in (
            "tech stack",
            "stack",
            "framework",
            "library",
            "depends on",
            "dependency",
            "uses ",
            "built with",
        )
    ):
        return "tech_stack"
    if any(
        cue in lowered
        for cue in ("progress", "milestone", "completed", "implemented", "phase", "status:")
    ):
        return "development_progress"
    if any(
        cue in lowered
        for cue in ("architecture", "component", "service boundary", "module", "database schema")
    ):
        return "architecture"
    return "project_note"


def classify_memory(
    content: str,
    *,
    hint: str | None = None,
    project_id: str | None = None,
    source_type: str = "conversation",
) -> str:
    """Classify a statement into a canonical memory category."""
    if hint:
        hinted = normalize_memory_type(hint, default="")
        if hinted:
            return hinted
    lowered = content.lower().strip()
    if not lowered:
        return "semantic"
    if _has_any(lowered, _PROCEDURAL_CUES) or (
        "verified workflow" in lowered or "tested workflow" in lowered
    ):
        return "procedural"
    if project_id or _has_any(lowered, _PROJECT_CUES):
        if _has_any(lowered, _PERSONAL_CUES) and not _has_any(
            lowered,
            ("we decided", "we chose", "architecture", "tech stack", "endpoint"),
        ):
            return "personal"
        return "project"
    if _has_any(lowered, _PERSONAL_CUES) or re.search(
        r"\b(?:my|i)\b.*\b(?:prefer|like|dislike|always|never|usually|favorite|favourite)\b",
        lowered,
    ):
        return "personal"
    if _has_any(lowered, _EPISODIC_CUES):
        return "episodic"
    if source_type == "task":
        return "episodic"
    return "semantic"


def estimate_importance(content: str, memory_type: str) -> float:
    """Heuristic importance score in the range [0.1, 1.0]."""
    base = {
        "personal": 0.78,
        "procedural": 0.8,
        "project": 0.72,
        "semantic": 0.5,
        "episodic": 0.38,
    }.get(memory_type, 0.5)
    lowered = content.lower()
    boost = 0.0
    if any(cue in lowered for cue in ("remember", "important", "always", "never", "must")):
        boost += 0.12
    if any(cue in lowered for cue in ("prefer", "architecture", "design decision", "api contract")):
        boost += 0.08
    if any(cue in lowered for cue in ("error", "issue", "problem")) and memory_type != "episodic":
        boost -= 0.04
    return max(0.1, min(1.0, base + boost))


def estimate_confidence(content: str, memory_type: str) -> float:
    """Heuristic confidence score based on explicitness of the statement."""
    lowered = content.lower()
    if any(cue in lowered for cue in ("remember", "note that", "my name is")):
        return 0.92
    if any(cue in lowered for cue in ("i prefer", "i like", "i always", "i never", "we decided")):
        return 0.86
    if memory_type == "project":
        return 0.82
    if memory_type == "procedural":
        return 0.88
    if memory_type == "episodic":
        return 0.68
    return 0.74


def _normalize_steps(steps: Any) -> list[str]:
    if steps is None:
        return []
    if isinstance(steps, str):
        lines = [line.strip() for line in steps.splitlines() if line.strip()]
        if len(lines) <= 1:
            lines = [segment.strip() for segment in re.split(r"\s*(?:;|->|\|)\s*", steps) if segment.strip()]
        return [
            _BULLET_PREFIX_RE.sub("", re.sub(r"^\d+[.)]\s*", "", line)).strip()
            for line in lines
            if line.strip()
        ]
    if isinstance(steps, (list, tuple)):
        result: list[str] = []
        for item in steps:
            if isinstance(item, Mapping):
                text = item.get("instruction") or item.get("description") or item.get("step") or str(item)
            else:
                text = str(item)
            cleaned = _BULLET_PREFIX_RE.sub("", re.sub(r"^\d+[.)]\s*", "", text)).strip()
            if cleaned:
                result.append(cleaned)
        return result
    return [str(steps).strip()]


def build_procedural_candidate(
    *,
    name: str,
    steps: Any,
    tested: bool,
    verification_evidence: str | None = None,
    project_id: str | None = None,
    source_type: str = "workflow",
    source_id: str | None = None,
    tags: list[str] | None = None,
) -> MemoryCandidate | None:
    """Build a procedural memory candidate only from verified workflows."""
    normalized_steps = _normalize_steps(steps)
    if not tested or not verification_evidence or not normalized_steps:
        return None
    clean_name = " ".join(str(name or "Verified workflow").split()).strip() or "Verified workflow"
    numbered = " ".join(f"{index}. {step}" for index, step in enumerate(normalized_steps, 1))
    content = f"Verified workflow: {clean_name}. Steps: {numbered}"
    return MemoryCandidate(
        content=content,
        memory_type="procedural",
        importance=0.82,
        confidence=0.92,
        summary=f"Verified workflow: {clean_name}",
        structured_data={
            "project_memory_kind": "workflow",
            "workflow_name": clean_name,
            "steps": normalized_steps,
            "tested": True,
            "verification_evidence": str(verification_evidence),
        },
        tags=list(dict.fromkeys(["workflow", "verified", *(tags or [])])),
        project_id=project_id,
        scope="project" if project_id else "personal",
        source_type=source_type,
        source_id=source_id,
        metadata={
            "reason": "verified_workflow",
            "tested": True,
            "verification_evidence": str(verification_evidence),
        },
        title=clean_name,
        excerpt=content[:400],
        reason="verified_workflow",
    )


def _compact_value(value: Any, *, max_length: int = 320) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return " ".join(value.split())[:max_length]
    if isinstance(value, Mapping):
        parts = [f"{key}: {_compact_value(item, max_length=120)}" for key, item in value.items() if item not in (None, "", [], {})]
        return "; ".join(parts)[:max_length]
    if isinstance(value, (list, tuple, set)):
        parts = [_compact_value(item, max_length=120) for item in value]
        return "; ".join(part for part in parts if part)[:max_length]
    return str(value)[:max_length]


def _dedupe_candidates(candidates: list[MemoryCandidate], max_items: int) -> list[MemoryCandidate]:
    kept: list[MemoryCandidate] = []
    for candidate in candidates:
        if not candidate.content:
            continue
        duplicate = False
        for existing in kept:
            if existing.memory_type == candidate.memory_type:
                if existing.content.lower() == candidate.content.lower():
                    duplicate = True
                    break
                ratio = SequenceMatcher(
                    None, existing.content.lower(), candidate.content.lower()
                ).ratio()
                if ratio >= 0.93:
                    duplicate = True
                    break
        if not duplicate:
            kept.append(candidate)
        if len(kept) >= max_items:
            break
    return kept


class MemoryExtractor:
    """Deterministic memory extraction independent of individual agents."""

    def extract_from_conversation(
        self,
        messages: Sequence[Mapping[str, Any] | tuple[str, str] | str],
        *,
        source_id: str | None = None,
        project_id: str | None = None,
        max_items: int = 5,
    ) -> list[MemoryCandidate]:
        """Extract memory candidates from user-authored conversation content."""
        normalized = self._normalize_messages(messages)
        candidates: list[MemoryCandidate] = []
        for message in normalized:
            role = str(message.get("role", "user")).lower()
            if role not in ("user", "owner", "human", ""):
                # Assistant summaries are deliberately not trusted as memory facts.
                continue
            content = str(message.get("content", "")).strip()
            if not content:
                continue
            for sentence in split_sentences(content):
                candidate = self._candidate_from_sentence(
                    sentence,
                    source_id=source_id,
                    project_id=project_id,
                )
                if candidate is not None:
                    candidates.append(candidate)
        return _dedupe_candidates(candidates, max(1, int(max_items)))

    @staticmethod
    def _normalize_messages(
        messages: Sequence[Mapping[str, Any] | tuple[str, str] | str],
    ) -> list[dict[str, Any]]:
        if isinstance(messages, str):
            return [{"role": "user", "content": messages}]
        result: list[dict[str, Any]] = []
        for item in messages:
            if isinstance(item, str):
                result.append({"role": "user", "content": item})
            elif isinstance(item, Mapping):
                result.append(
                    {
                        "role": item.get("role", "user"),
                        "content": item.get("content", item.get("text", "")),
                    }
                )
            elif isinstance(item, tuple) and len(item) >= 2:
                result.append({"role": item[0], "content": item[1]})
        return result

    def _candidate_from_sentence(
        self,
        sentence: str,
        *,
        source_id: str | None,
        project_id: str | None,
    ) -> MemoryCandidate | None:
        cleaned = " ".join(_BULLET_PREFIX_RE.sub("", sentence).split()).strip()
        if len(cleaned) < 8 or cleaned.endswith("?"):
            return None
        lowered = cleaned.lower()
        if lowered in {"thanks", "thank you", "ok", "okay", "got it", "sounds good"}:
            return None

        explicit = _EXPLICIT_REMEMBER_RE.search(cleaned)
        if explicit:
            extracted = explicit.group(1).strip(" .")
            if len(extracted) >= 4:
                candidate = self._make_candidate(
                    extracted,
                    project_id=project_id,
                    source_id=source_id,
                    force_explicit=True,
                )
                if candidate is not None:
                    candidate.content = extracted
                    candidate.summary = extracted[:160]
                    return candidate

        is_personal = _has_any(lowered, _PERSONAL_CUES) or (
            lowered.startswith(("my ", "i "))
            and any(
                cue in lowered
                for cue in ("prefer", "like", "dislike", "hate", "always", "never", "usually")
            )
        )
        is_project = bool(project_id and _has_any(lowered, _PROJECT_CUES + _ERROR_CUES + _EPISODIC_CUES)) or _has_any(
            lowered, _PROJECT_CUES
        )
        is_episodic = _has_any(lowered, _EPISODIC_CUES)
        is_error = _has_any(lowered, _ERROR_CUES)
        decision = _DECISION_RE.search(cleaned)
        is_procedural_cue = _has_any(lowered, _PROCEDURAL_CUES)

        if not (
            is_personal
            or is_project
            or is_episodic
            or is_error
            or decision is not None
            or is_procedural_cue
        ):
            return None

        # Raw conversational commands should never become procedural memory; only
        # explicitly verified workflows may be stored as procedural memory.
        if is_procedural_cue:
            return None

        return self._make_candidate(cleaned, project_id=project_id, source_id=source_id)

    def _make_candidate(
        self,
        content: str,
        *,
        project_id: str | None,
        source_id: str | None,
        force_explicit: bool = False,
        memory_type_hint: str | None = None,
        source_type: str = "conversation",
    ) -> MemoryCandidate | None:
        text = " ".join(content.split()).strip(" .")
        if len(text) < 4:
            return None
        lowered = text.lower()
        if force_explicit or "remember" in lowered:
            memory_type = memory_type_hint or classify_memory(
                text, project_id=project_id, source_type=source_type
            )
            if memory_type == "semantic" and _has_any(lowered, _PERSONAL_CUES):
                memory_type = "personal"
        else:
            memory_type = memory_type_hint or classify_memory(
                text, project_id=project_id, source_type=source_type
            )
        if memory_type == "procedural":
            return None
        importance = estimate_importance(text, memory_type)
        confidence = estimate_confidence(text, memory_type)
        if force_explicit:
            importance = min(1.0, importance + 0.08)
            confidence = max(confidence, 0.9)
        structured_data: dict[str, Any] = {}
        tags: list[str] = [memory_type]
        if memory_type == "project":
            kind = detect_project_memory_kind(text)
            structured_data["project_memory_kind"] = kind
            tags.append(kind)
        elif memory_type == "personal":
            if any(cue in lowered for cue in ("prefer", "like", "dislike", "hate", "favorite", "favourite")):
                structured_data["kind"] = "preference"
                tags.append("preference")
            else:
                structured_data["kind"] = "profile"
        elif memory_type == "episodic":
            structured_data["kind"] = "event"
            if _has_any(lowered, _ERROR_CUES):
                structured_data["outcome"] = "error"
        scope = "project" if memory_type == "project" and project_id else "personal"
        reason = "explicit" if force_explicit else f"{memory_type}_cue"
        return MemoryCandidate(
            content=text,
            memory_type=memory_type,
            importance=importance,
            confidence=confidence,
            summary=text[:160],
            structured_data=structured_data,
            tags=list(dict.fromkeys(tags)),
            project_id=project_id,
            scope=scope,
            source_type=source_type,
            source_id=source_id,
            metadata={"reason": reason, "extracted": True},
            excerpt=text[:400],
            reason=reason,
        )

    def extract_from_task(
        self,
        task: Mapping[str, Any],
        *,
        source_id: str | None = None,
        project_id: str | None = None,
        verified: bool | None = None,
        max_items: int = 5,
    ) -> list[MemoryCandidate]:
        """Extract project, episodic, and verified procedural memories from a task."""
        candidates: list[MemoryCandidate] = []
        resolved_project = project_id or task.get("project_id")
        resolved_source = source_id or task.get("task_id") or task.get("id")
        resolved_source = str(resolved_source) if resolved_source else None
        title = str(task.get("title") or task.get("name") or task.get("prompt") or "").strip()
        description = str(task.get("description") or "").strip()
        status = str(task.get("status") or "").strip().lower()
        output = task.get("output") or task.get("result") or task.get("summary") or task.get("output_payload")
        if isinstance(output, Mapping):
            output_text = _compact_value(output, max_length=500)
        else:
            output_text = _compact_value(output, max_length=500)

        if title or description:
            if status in ("completed", "failed", "blocked", "cancelled", "done", "success"):
                detail = description or output_text or title
                content = f"Task '{title or 'untitled'}' {status}: {detail}"
                if project_id or resolved_project:
                    kind = "previous_error" if status == "failed" else "development_progress"
                    candidates.append(
                        MemoryCandidate(
                            content=content[:900],
                            memory_type="project",
                            importance=0.55 if status == "completed" else 0.5,
                            confidence=0.8,
                            structured_data={
                                "project_memory_kind": kind,
                                "task_id": resolved_source,
                                "task_status": status,
                                "description": description[:300],
                            },
                            tags=["project", kind, "task"],
                            project_id=str(resolved_project) if resolved_project else None,
                            scope="project" if resolved_project else "personal",
                            source_type="task",
                            source_id=resolved_source,
                            metadata={"extracted": True, "task_status": status},
                            reason=f"task_{status}",
                        )
                    )
                elif title:
                    candidates.append(
                        MemoryCandidate(
                            content=f"Task: {title}. {description}".strip(),
                            memory_type="episodic",
                            importance=0.35,
                            confidence=0.7,
                            structured_data={
                                "kind": "task",
                                "task_id": resolved_source,
                                "task_status": status or "unknown",
                            },
                            tags=["episodic", "task"],
                            project_id=str(resolved_project) if resolved_project else None,
                            scope="project" if resolved_project else "personal",
                            source_type="task",
                            source_id=resolved_source,
                            metadata={"extracted": True},
                            reason="task_summary",
                        )
                    )

        facet_keys: dict[str, tuple[str, ...]] = {
            "architecture": ("architecture", "architecture_map", "components"),
            "design_decision": ("design_decisions", "decisions", "adr"),
            "tech_stack": ("tech_stack", "dependencies", "libraries"),
            "important_file": ("important_files", "files_changed", "files"),
            "api_contract": ("api_contracts", "api_map", "endpoints"),
            "known_problem": ("known_problems", "issues", "limitations"),
            "previous_error": ("previous_errors", "errors", "failures"),
            "development_progress": ("development_progress", "progress", "milestones"),
        }
        for kind, keys in facet_keys.items():
            values: list[Any] = []
            for key in keys:
                value = task.get(key)
                if value:
                    if isinstance(value, (list, tuple, set)):
                        values.extend(value)
                    else:
                        values.append(value)
            if not values:
                continue
            summary = _compact_value(values, max_length=900)
            if not summary:
                continue
            candidates.append(
                MemoryCandidate(
                    content=f"Project {kind.replace('_', ' ')}: {summary}",
                    memory_type="project" if resolved_project else "semantic",
                    importance=0.72,
                    confidence=0.84,
                    structured_data={
                        "project_memory_kind": kind,
                        "items": values if isinstance(values, list) else [values],
                        "task_id": resolved_source,
                    },
                    tags=["project", kind],
                    project_id=str(resolved_project) if resolved_project else None,
                    scope="project" if resolved_project else "personal",
                    source_type="task",
                    source_id=resolved_source,
                    metadata={"extracted": True, "facet": kind},
                    reason="task_facet",
                )
            )

        error_value = task.get("error") or task.get("last_error")
        if error_value:
            content = f"Previous error: {_compact_value(error_value, max_length=500)}"
            candidates.append(
                MemoryCandidate(
                    content=content,
                    memory_type="project" if resolved_project else "episodic",
                    importance=0.62,
                    confidence=0.82,
                    structured_data={
                        "project_memory_kind": "previous_error"
                        if resolved_project
                        else "error",
                        "task_id": resolved_source,
                    },
                    tags=["project" if resolved_project else "episodic", "error"],
                    project_id=str(resolved_project) if resolved_project else None,
                    scope="project" if resolved_project else "personal",
                    source_type="task",
                    source_id=resolved_source,
                    metadata={"extracted": True},
                    reason="task_error",
                )
            )

        verified_workflow = self._is_verified(task, verified)
        steps = task.get("steps") or task.get("instructions") or task.get("workflow")
        evidence = task.get("verification_evidence") or task.get("test_evidence")
        if verified_workflow and steps:
            procedural = build_procedural_candidate(
                name=title or "Task workflow",
                steps=steps,
                tested=True,
                verification_evidence=(
                    str(evidence)
                    if evidence
                    else "Task verification marked passed"
                ),
                project_id=str(resolved_project) if resolved_project else None,
                source_type="task",
                source_id=resolved_source,
                tags=["task"],
            )
            if procedural is not None:
                candidates.append(procedural)

        return _dedupe_candidates(candidates, max(1, int(max_items)))

    @staticmethod
    def _is_verified(task: Mapping[str, Any], explicit: bool | None) -> bool:
        if explicit is not None:
            return bool(explicit)
        if task.get("verified") is True or task.get("tests_passed") is True:
            return True
        status = str(task.get("verification_status") or task.get("verification") or "").lower()
        if status in ("passed", "passing", "verified", "success", "successful", "ok"):
            return True
        task_status = str(task.get("status") or "").lower()
        return task_status in ("completed", "done", "success") and bool(
            task.get("tests_passed") or task.get("verified")
        )


_FACET_KEYS: dict[str, tuple[str, ...]] = {
    "architecture": ("architecture", "architecture_map", "architecture_notes", "components"),
    "design_decision": ("design_decisions", "decisions"),
    "tech_stack": ("tech_stack", "dependencies", "languages", "frameworks"),
    "important_file": ("important_files", "file_index", "relevant_files"),
    "api_contract": ("api_contracts", "api_map", "endpoints", "routes"),
    "known_problem": ("known_problems", "issues", "problems"),
    "previous_error": ("previous_errors", "errors", "failures"),
    "development_progress": ("development_progress", "progress", "git_history", "status"),
}


def project_knowledge_to_candidates(
    knowledge: Mapping[str, Any],
    *,
    project_id: str,
    source_id: str | None = None,
    source_type: str = "project",
) -> list[MemoryCandidate]:
    """Convert project index/snapshot data into project-scoped memories."""
    project_key = str(project_id)
    candidates: list[MemoryCandidate] = []
    architecture_extras: list[Any] = []
    for schema_key in ("database_schema", "database_tables"):
        value = knowledge.get(schema_key)
        if value:
            architecture_extras.extend(value if isinstance(value, (list, tuple, set)) else [value])

    for kind, keys in _FACET_KEYS.items():
        values: list[Any] = []
        for key in keys:
            value = knowledge.get(key)
            if value in (None, "", [], {}):
                continue
            if isinstance(value, (list, tuple, set)):
                values.extend(value)
            elif isinstance(value, Mapping):
                values.append(value)
            else:
                values.append(value)
        if kind == "architecture" and architecture_extras:
            values.extend(architecture_extras)
        if not values:
            continue
        summary = _compact_value(values, max_length=900)
        if not summary:
            continue
        candidate = MemoryCandidate(
            content=f"Project {kind.replace('_', ' ')}: {summary}",
            memory_type="project",
            importance=0.72 if kind in ("architecture", "design_decision", "api_contract", "tech_stack") else 0.64,
            confidence=0.86,
            structured_data={
                "project_memory_kind": kind,
                "items": values,
                "project_id": project_key,
            },
            tags=list(dict.fromkeys(["project", kind])),
            project_id=project_key,
            scope="project",
            source_type=source_type,
            source_id=source_id or project_key,
            metadata={"extracted": True, "facet": kind},
            title=f"Project {kind.replace('_', ' ')}",
            excerpt=summary[:400],
            reason="project_knowledge",
        )
        candidates.append(candidate)
    return candidates
