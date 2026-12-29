"""Task analysis, hybrid semantic + keyword retrieval, and ranking for memories."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from .embeddings import EmbeddingProvider, cosine_similarity, tokenize
from .models import MemoryRecord, MemorySearchHit, TaskAnalysis

_UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I
)
_PROJECT_HINT_RE = re.compile(
    r"\b(?:project|repo|repository)\s+(?:id\s+)?([a-z0-9][\w.-]{1,60})", re.I
)

_TYPE_CUES: dict[str, tuple[str, ...]] = {
    "personal": (
        "preference",
        "preferences",
        "prefer",
        "my ",
        "about me",
        "profile",
        "favorite",
        "favourite",
    ),
    "procedural": (
        "workflow",
        "procedure",
        "runbook",
        "playbook",
        "how to",
        "steps",
        "command",
    ),
    "project": (
        "project",
        "architecture",
        "api contract",
        "tech stack",
        "repository",
        "endpoint",
        "migration",
        "design decision",
    ),
    "episodic": (
        "last time",
        "yesterday",
        "previous session",
        "earlier",
        "history",
        "timeline",
    ),
}


def analyze_task(query: str, *, project_id: str | None = None) -> TaskAnalysis:
    """Identify the likely task type, project hint, and normalized search terms."""
    raw = (query or "").strip()
    normalized = " ".join(raw.lower().split())
    search_terms = list(dict.fromkeys(tokenize(raw)))
    likely_type: str | None = None
    if normalized:
        for memory_type, cues in _TYPE_CUES.items():
            if any(cue in normalized for cue in cues):
                likely_type = memory_type
                break
    project_hint = project_id
    if not project_hint:
        uuid_match = _UUID_RE.search(raw)
        if uuid_match:
            project_hint = uuid_match.group(0)
        else:
            project_match = _PROJECT_HINT_RE.search(raw)
            if project_match:
                project_hint = project_match.group(1)
    return TaskAnalysis(
        original_query=query or "",
        normalized_query=normalized,
        search_terms=search_terms,
        likely_type=likely_type,
        project_hint=project_hint,
        is_empty=not normalized,
    )


def _record_haystack(record: MemoryRecord) -> str:
    parts = [
        record.content,
        record.summary,
        " ".join(record.tags or []),
        record.project_id or "",
        record.memory_type,
        str(record.structured_data.get("project_memory_kind", "")),
    ]
    return " ".join(part for part in parts if part).lower()


def keyword_match_score(
    query: str,
    record: MemoryRecord,
    *,
    query_terms: Sequence[str] | None = None,
) -> tuple[float, list[str]]:
    """Return a normalized keyword/full-text score and matched terms."""
    normalized_query = " ".join((query or "").lower().split())
    if not normalized_query:
        return 0.0, []
    haystack = _record_haystack(record)
    if not haystack:
        return 0.0, []
    score = 0.0
    matched: list[str] = []
    if normalized_query in haystack:
        score = 0.92
        matched.append(normalized_query)

    terms = (
        list(dict.fromkeys(query_terms))
        if query_terms is not None
        else list(dict.fromkeys(tokenize(query)))
    )
    if not terms:
        return score, matched

    haystack_tokens = set(tokenize(haystack))
    overlap: list[str] = []
    for term in terms:
        if term in haystack_tokens or (len(term) >= 3 and term in haystack):
            overlap.append(term)
    if overlap:
        coverage = len(overlap) / max(1, len(set(terms)))
        lexical = 0.85 * coverage
        # Exact single-token hits still count strongly.
        if len(set(terms)) == 1:
            lexical = 0.8
        score = max(score, lexical)
        for term in overlap:
            if term not in matched:
                matched.append(term)
    return min(1.0, score), matched


def semantic_similarity(
    query_vector: Sequence[float],
    record_vector: Sequence[float] | None,
) -> float:
    """Return a clamped semantic similarity in [0, 1]."""
    if not query_vector or not record_vector:
        return 0.0
    similarity = cosine_similarity(list(query_vector), list(record_vector))
    return max(0.0, min(1.0, similarity))


def combine_scores(
    *,
    semantic: float,
    keyword: float,
    importance: float,
    memory_type: str,
    age_days: float | None = None,
) -> float:
    """Combine semantic similarity, lexical relevance, and small quality boosts."""
    score = 0.58 * semantic + 0.42 * keyword
    score += 0.035 * max(0.0, min(1.0, importance))
    if memory_type in ("procedural", "personal"):
        score += 0.005
    if age_days is not None and age_days >= 0:
        # Very small recency boost for recently updated memories.
        recency = max(0.0, 1.0 - min(age_days, 365.0) / 365.0)
        score += 0.01 * recency
    return max(0.0, min(1.0, score))


def _record_age_days(record: MemoryRecord, now: datetime) -> float | None:
    reference = record.updated_at or record.created_at
    if reference is None:
        return None
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=UTC)
    return max(0.0, (now - reference).total_seconds() / 86400.0)


def rank_memories(
    query: str,
    records: Sequence[MemoryRecord],
    *,
    query_vector: Sequence[float],
    record_vectors: dict[str, Sequence[float]],
    embedder: EmbeddingProvider,
    limit: int = 10,
    offset: int = 0,
    min_score: float | None = None,
    now: datetime | None = None,
    record_access: bool | None = None,
) -> list[MemorySearchHit]:
    """Score, filter, sort, and slice candidate memories using hybrid retrieval."""
    analysis = analyze_task(query)
    if analysis.is_empty:
        ordered = sorted(
            records,
            key=lambda item: (
                item.updated_at or item.created_at or datetime.min.replace(tzinfo=UTC)
            ),
            reverse=True,
        )
        return [
            MemorySearchHit(record=record, score=0.0, reason="recent")
            for record in ordered[offset : offset + limit]
        ]

    reference_now = now or datetime.now(UTC)
    threshold = 0.06 if min_score is None else float(min_score)
    hits: list[MemorySearchHit] = []
    for record in records:
        vector = record_vectors.get(record.id)
        if vector is None:
            vector = embedder.embed(record.content)
        semantic = semantic_similarity(query_vector, vector)
        keyword, matched_terms = keyword_match_score(
            analysis.original_query,
            record,
            query_terms=analysis.search_terms,
        )
        combined = combine_scores(
            semantic=semantic,
            keyword=keyword,
            importance=record.importance,
            memory_type=record.memory_type,
            age_days=_record_age_days(record, reference_now),
        )
        # Keep strong lexical matches even when embeddings are sparse, while
        # filtering unrelated semantic hash collisions.
        if combined < threshold and keyword < 0.5:
            continue
        if keyword == 0.0 and (semantic < 0.55 or combined < max(threshold, 0.35)):
            # Pure semantic matches are too noisy for the local hashed embedder
            # unless they are very close and carry a meaningful combined score.
            continue
        reason = "hybrid"
        if keyword >= 0.8 and semantic < 0.15:
            reason = "keyword"
        elif semantic >= 0.35 and keyword == 0.0:
            reason = "semantic"
        hits.append(
            MemorySearchHit(
                record=record,
                score=combined,
                semantic_score=semantic,
                keyword_score=keyword,
                matched_terms=matched_terms,
                reason=reason,
            )
        )

    hits.sort(
        key=lambda hit: (
            hit.score,
            hit.record.importance,
            hit.record.updated_at or hit.record.created_at or datetime.min.replace(tzinfo=UTC),
        ),
        reverse=True,
    )
    return hits[offset : offset + limit]


def serialize_context_memories(hits: Sequence[MemorySearchHit]) -> list[dict[str, Any]]:
    """Convert retrieval hits into compact context records for prompts."""
    results: list[dict[str, Any]] = []
    for hit in hits:
        record = hit.record
        results.append(
            {
                "id": record.id,
                "content": record.content,
                "summary": record.summary,
                "type": record.memory_type,
                "scope": record.scope,
                "project_id": record.project_id,
                "tags": list(record.tags),
                "importance": record.importance,
                "confidence": record.confidence,
                "score": round(hit.score, 4),
                "match_reason": hit.reason,
                "source_type": record.source_type,
            }
        )
    return results
