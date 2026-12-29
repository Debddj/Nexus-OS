"""Typed memory models for Nexus OS Phase 7 personalised memory."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class MemoryType(str, Enum):
    """Canonical memory categories stored by Nexus OS."""

    PERSONAL = "personal"
    EPISODIC = "episodic"
    SEMANTIC = "semantic"
    PROCEDURAL = "procedural"
    PROJECT = "project"


MEMORY_TYPES: tuple[str, ...] = tuple(item.value for item in MemoryType)

_LEGACY_TYPE_ALIASES: dict[str, str] = {
    "conversation": MemoryType.EPISODIC.value,
    "fact": MemoryType.SEMANTIC.value,
    "knowledge": MemoryType.SEMANTIC.value,
    "preference": MemoryType.PERSONAL.value,
    "preferences": MemoryType.PERSONAL.value,
    "workflow": MemoryType.PROCEDURAL.value,
    "procedure": MemoryType.PROCEDURAL.value,
    "task": MemoryType.EPISODIC.value,
}

VALID_MEMORY_STATUSES: tuple[str, ...] = (
    "active",
    "pending_approval",
    "rejected",
    "outdated",
    "archived",
)

VALID_APPROVAL_STATUSES: tuple[str, ...] = ("approved", "pending", "rejected", "auto")

VALID_SOURCE_TYPES: tuple[str, ...] = (
    "user",
    "conversation",
    "agent",
    "task",
    "project",
    "workflow",
    "system",
    "consolidation",
)

VALID_RELATIONSHIP_TYPES: tuple[str, ...] = (
    "related_to",
    "duplicates",
    "supersedes",
    "contradicts",
    "derived_from",
    "part_of",
    "resolved_by",
)


def normalize_memory_type(value: str | None, default: str = MemoryType.SEMANTIC.value) -> str:
    """Return a canonical memory type, mapping legacy labels to categories."""
    if not value:
        return default
    normalized = str(value).strip().lower()
    if normalized in MEMORY_TYPES:
        return normalized
    return _LEGACY_TYPE_ALIASES.get(normalized, default)


def clamp_float(value: float | None, default: float, minimum: float = 0.0, maximum: float = 1.0) -> float:
    """Clamp an optional float value into an inclusive numeric range."""
    if value is None:
        return default
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, numeric))


@dataclass
class MemoryRecord:
    """Serialisable memory record returned by the Memory Manager.

    The first four positional fields preserve the original Phase 1 stub contract
    ``MemoryRecord(id, content, memory_type="semantic", metadata={})``.
    """

    id: str
    content: str
    memory_type: str = MemoryType.SEMANTIC.value
    metadata: dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    structured_data: dict[str, Any] = field(default_factory=dict)
    source_type: str = "user"
    source_id: str | None = None
    project_id: str | None = None
    scope: str = "personal"
    tags: list[str] = field(default_factory=list)
    importance: float = 0.5
    confidence: float = 0.8
    status: str = "active"
    approval_status: str = "approved"
    expiration_at: datetime | None = None
    last_accessed_at: datetime | None = None
    access_count: int = 0
    owner_id: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    def __post_init__(self) -> None:
        self.memory_type = normalize_memory_type(self.memory_type)
        self.importance = clamp_float(self.importance, 0.5)
        self.confidence = clamp_float(self.confidence, 0.8)
        if not isinstance(self.tags, list):
            self.tags = list(self.tags or [])
        if not isinstance(self.metadata, dict):
            self.metadata = dict(self.metadata or {})
        if not isinstance(self.structured_data, dict):
            self.structured_data = dict(self.structured_data or {})

    @property
    def is_active(self) -> bool:
        return self.status == "active" and self.approval_status != "pending"

    def is_expired(self, now: datetime | None = None) -> bool:
        if self.expiration_at is None:
            return False
        reference = now or datetime.now(self.expiration_at.tzinfo)
        return self.expiration_at <= reference

    def to_dict(self, *, iso: bool = False) -> dict[str, Any]:
        """Return a JSON-friendly dictionary representation."""
        created = self.created_at
        updated = self.updated_at
        expiration = self.expiration_at
        last_access = self.last_accessed_at
        if iso:
            created = created.isoformat() if created else None
            updated = updated.isoformat() if updated else None
            expiration = expiration.isoformat() if expiration else None
            last_access = last_access.isoformat() if last_access else None
        return {
            "id": self.id,
            "content": self.content,
            "type": self.memory_type,
            "memory_type": self.memory_type,
            "summary": self.summary,
            "structured_data": self.structured_data,
            "source_type": self.source_type,
            "source_id": self.source_id,
            "project_id": self.project_id,
            "scope": self.scope,
            "tags": self.tags,
            "importance": self.importance,
            "confidence": self.confidence,
            "status": self.status,
            "approval_status": self.approval_status,
            "expiration_at": expiration,
            "last_accessed_at": last_access,
            "access_count": self.access_count,
            "metadata": self.metadata,
            "owner_id": self.owner_id,
            "created_at": created,
            "updated_at": updated,
        }


@dataclass
class MemorySource:
    """Original provenance attached to a stored memory."""

    id: str
    memory_id: str
    source_type: str = "user"
    source_id: str | None = None
    title: str = ""
    excerpt: str = ""
    occurred_at: datetime | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    owner_id: str | None = None
    created_at: datetime | None = None

    def to_dict(self, *, iso: bool = False) -> dict[str, Any]:
        occurred = self.occurred_at
        created = self.created_at
        if iso:
            occurred = occurred.isoformat() if occurred else None
            created = created.isoformat() if created else None
        return {
            "id": self.id,
            "memory_id": self.memory_id,
            "source_type": self.source_type,
            "source_id": self.source_id,
            "title": self.title,
            "excerpt": self.excerpt,
            "occurred_at": occurred,
            "metadata": self.metadata,
            "created_at": created,
        }


@dataclass
class MemoryRelationshipRecord:
    """Typed link between two memories."""

    id: str
    source_memory_id: str
    target_memory_id: str
    relationship_type: str
    confidence: float = 0.8
    rationale: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    status: str = "active"
    owner_id: str | None = None
    created_at: datetime | None = None

    def to_dict(self, *, iso: bool = False) -> dict[str, Any]:
        created = self.created_at
        if iso:
            created = created.isoformat() if created else None
        return {
            "id": self.id,
            "source_memory_id": self.source_memory_id,
            "target_memory_id": self.target_memory_id,
            "relationship_type": self.relationship_type,
            "confidence": self.confidence,
            "rationale": self.rationale,
            "metadata": self.metadata,
            "status": self.status,
            "created_at": created,
        }


@dataclass
class MemoryAccessEvent:
    """Audit record for memory retrieval or maintenance access."""

    id: str
    memory_id: str
    access_type: str = "retrieve"
    query: str = ""
    score: float | None = None
    context: dict[str, Any] = field(default_factory=dict)
    accessed_at: datetime | None = None
    owner_id: str | None = None

    def to_dict(self, *, iso: bool = False) -> dict[str, Any]:
        accessed = self.accessed_at
        if iso:
            accessed = accessed.isoformat() if accessed else None
        return {
            "id": self.id,
            "memory_id": self.memory_id,
            "access_type": self.access_type,
            "query": self.query,
            "score": self.score,
            "context": self.context,
            "accessed_at": accessed,
        }


@dataclass
class MemoryCandidate:
    """Memory extracted from conversation, task, or project knowledge."""

    content: str
    memory_type: str = MemoryType.SEMANTIC.value
    importance: float = 0.5
    confidence: float = 0.75
    summary: str = ""
    structured_data: dict[str, Any] = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)
    project_id: str | None = None
    scope: str = "personal"
    source_type: str = "conversation"
    source_id: str | None = None
    expiration_at: datetime | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    title: str = ""
    excerpt: str = ""
    reason: str = ""

    def __post_init__(self) -> None:
        self.content = " ".join(str(self.content or "").split()).strip()
        self.memory_type = normalize_memory_type(self.memory_type)
        self.importance = clamp_float(self.importance, 0.5)
        self.confidence = clamp_float(self.confidence, 0.75)
        if not self.summary:
            self.summary = self.content[:160]
        if not self.excerpt:
            self.excerpt = self.content[:400]
        if not self.title:
            self.title = f"{self.memory_type.title()} memory"

    def to_dict(self) -> dict[str, Any]:
        return {
            "content": self.content,
            "type": self.memory_type,
            "memory_type": self.memory_type,
            "importance": self.importance,
            "confidence": self.confidence,
            "summary": self.summary,
            "structured_data": self.structured_data,
            "tags": self.tags,
            "project_id": self.project_id,
            "scope": self.scope,
            "source_type": self.source_type,
            "source_id": self.source_id,
            "expiration_at": self.expiration_at.isoformat() if self.expiration_at else None,
            "metadata": self.metadata,
            "reason": self.reason,
        }


@dataclass
class MemorySettings:
    """User-configurable extraction and consolidation policy."""

    auto_capture_enabled: bool = True
    approval_required: bool = True
    approval_importance_threshold: float = 0.6
    auto_capture_types: list[str] = field(default_factory=lambda: list(MEMORY_TYPES))
    min_confidence: float = 0.6
    max_memories_per_extraction: int = 5
    retention_days: int | None = None
    consolidation_enabled: bool = True
    duplicate_threshold: float = 0.92
    contradiction_threshold: float = 0.55
    contradiction_importance_threshold: float = 0.5

    def __post_init__(self) -> None:
        self.approval_importance_threshold = clamp_float(
            self.approval_importance_threshold, 0.6
        )
        self.min_confidence = clamp_float(self.min_confidence, 0.6)
        self.duplicate_threshold = clamp_float(self.duplicate_threshold, 0.92, 0.5, 1.0)
        self.contradiction_threshold = clamp_float(
            self.contradiction_threshold, 0.55, 0.2, 1.0
        )
        self.contradiction_importance_threshold = clamp_float(
            self.contradiction_importance_threshold, 0.5
        )
        self.max_memories_per_extraction = max(1, int(self.max_memories_per_extraction or 5))
        if self.retention_days is not None:
            self.retention_days = max(1, int(self.retention_days))
        cleaned_types: list[str] = []
        for item in self.auto_capture_types or list(MEMORY_TYPES):
            normalized = normalize_memory_type(str(item), default="")
            if normalized and normalized not in cleaned_types:
                cleaned_types.append(normalized)
        self.auto_capture_types = cleaned_types or list(MEMORY_TYPES)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> MemorySettings:
        """Build settings from persisted JSON, ignoring unknown keys."""
        if not data:
            return cls()
        allowed = {
            "auto_capture_enabled",
            "approval_required",
            "approval_importance_threshold",
            "auto_capture_types",
            "min_confidence",
            "max_memories_per_extraction",
            "retention_days",
            "consolidation_enabled",
            "duplicate_threshold",
            "contradiction_threshold",
            "contradiction_importance_threshold",
        }
        filtered = {key: value for key, value in data.items() if key in allowed}
        return cls(**filtered)

    def to_dict(self) -> dict[str, Any]:
        return {
            "auto_capture_enabled": self.auto_capture_enabled,
            "approval_required": self.approval_required,
            "approval_importance_threshold": self.approval_importance_threshold,
            "auto_capture_types": list(self.auto_capture_types),
            "min_confidence": self.min_confidence,
            "max_memories_per_extraction": self.max_memories_per_extraction,
            "retention_days": self.retention_days,
            "consolidation_enabled": self.consolidation_enabled,
            "duplicate_threshold": self.duplicate_threshold,
            "contradiction_threshold": self.contradiction_threshold,
            "contradiction_importance_threshold": self.contradiction_importance_threshold,
        }


@dataclass
class MemorySearchQuery:
    """Hybrid retrieval request."""

    query: str = ""
    memory_type: str | None = None
    project_id: str | None = None
    project_ids: list[str | None] | None = None
    scope: str | None = None
    scopes: list[str] | None = None
    tags: list[str] = field(default_factory=list)
    statuses: list[str] | None = None
    limit: int = 10
    offset: int = 0
    min_score: float | None = None
    include_pending: bool = False
    record_access: bool | None = None
    task_context: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.memory_type:
            self.memory_type = normalize_memory_type(self.memory_type)
        self.limit = max(1, min(100, int(self.limit or 10)))
        self.offset = max(0, int(self.offset or 0))
        if not self.statuses:
            statuses = ["active"]
            if self.include_pending:
                statuses.append("pending_approval")
            self.statuses = statuses


@dataclass
class MemorySearchHit:
    """Ranked retrieval hit with semantic and keyword breakdown."""

    record: MemoryRecord
    score: float
    semantic_score: float = 0.0
    keyword_score: float = 0.0
    matched_terms: list[str] = field(default_factory=list)
    reason: str = ""

    def to_dict(self, *, iso: bool = False) -> dict[str, Any]:
        data = self.record.to_dict(iso=iso)
        data.update(
            {
                "score": round(self.score, 6),
                "semantic_score": round(self.semantic_score, 6),
                "keyword_score": round(self.keyword_score, 6),
                "matched_terms": list(self.matched_terms),
                "reason": self.reason,
            }
        )
        return data


@dataclass
class TaskAnalysis:
    """Task understanding result used to build memory queries."""

    original_query: str
    normalized_query: str
    search_terms: list[str]
    likely_type: str | None = None
    project_hint: str | None = None
    is_empty: bool = False


@dataclass
class ConsolidationReport:
    """Outcome of a duplicate/contradiction consolidation pass."""

    applied: bool = True
    duplicates_found: list[dict[str, Any]] = field(default_factory=list)
    merged_ids: list[str] = field(default_factory=list)
    contradictions: list[dict[str, Any]] = field(default_factory=list)
    relationships_created: list[dict[str, Any]] = field(default_factory=list)
    outdated_ids: list[str] = field(default_factory=list)

    @property
    def requires_user_resolution(self) -> bool:
        return any(item.get("requires_user_resolution") for item in self.contradictions)

    def to_dict(self) -> dict[str, Any]:
        return {
            "applied": self.applied,
            "duplicates_found": self.duplicates_found,
            "merged_ids": self.merged_ids,
            "contradictions": self.contradictions,
            "relationships_created": self.relationships_created,
            "outdated_ids": self.outdated_ids,
            "requires_user_resolution": self.requires_user_resolution,
            "summary": {
                "duplicates": len(self.duplicates_found),
                "merged": len(self.merged_ids),
                "contradictions": len(self.contradictions),
                "outdated": len(self.outdated_ids),
            },
        }
