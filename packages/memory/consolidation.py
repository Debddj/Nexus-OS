"""Duplicate detection, contradiction analysis, and consolidation helpers."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from difflib import SequenceMatcher
from typing import Any

from .embeddings import EmbeddingProvider, cosine_similarity, tokenize
from .models import MemoryRecord

_WORD_RE = re.compile(r"[a-z0-9][a-z0-9+#_.-]*")
_PREFER_OVER_RE = re.compile(
    r"\bprefer(?:s|red|ring)?\s+([a-z0-9+#_.-]+)\s+"
    r"(?:over|to|rather than|instead of)\s+([a-z0-9+#_.-]+)",
    re.I,
)
_PREFERENCE_VALUE_RE = re.compile(
    r"\b(?:prefer(?:s|red|ring)?|use(?:s|d|ing)?|like(?:s|d)?|love(?:s|d)?|"
    r"favorite|favourite|choose|chose|is|are|should be)\b\s+(.+)",
    re.I,
)
_FRAME_WORDS: frozenset[str] = frozenset(
    {
        "i",
        "we",
        "my",
        "our",
        "me",
        "the",
        "a",
        "an",
        "to",
        "of",
        "for",
        "on",
        "in",
        "with",
        "is",
        "are",
        "am",
        "be",
        "been",
        "very",
        "really",
        "usually",
        "always",
        "never",
        "often",
        "rather",
        "instead",
        "than",
        "over",
        "versus",
        "vs",
        "and",
        "or",
        "but",
        "prefer",
        "prefers",
        "preferring",
        "preferred",
        "preference",
        "preferences",
        "like",
        "likes",
        "loved",
        "love",
        "loves",
        "hate",
        "hates",
        "dislike",
        "dislikes",
        "want",
        "wants",
        "use",
        "uses",
        "using",
        "used",
        "do",
        "does",
        "did",
        "not",
        "no",
        "dont",
        "doesnt",
        "avoid",
        "avoids",
        "should",
        "would",
        "could",
        "can",
        "will",
        "favorite",
        "favourite",
        "favorites",
        "favourites",
        "work",
        "works",
        "working",
        "tend",
        "tends",
        "about",
    }
)
_NEGATIVE_PATTERNS: tuple[str, ...] = (
    "do not",
    "does not",
    "dont",
    "don t",
    "never",
    "dislike",
    "hates",
    "hate",
    "avoid",
    "no longer",
    "not a fan",
)
_POSITIVE_PATTERNS: tuple[str, ...] = (
    "prefer",
    "like",
    "love",
    "always",
    "favor",
    "favour",
    "enabled",
    "use ",
    "uses ",
)
_VALUE_CUT_RE = re.compile(
    r"\s+(?:for|in|when|because|since|so that|while|during|on|at)\s+.*$",
    re.I,
)


@dataclass
class ContradictionMatch:
    """Detected contradiction between two memories."""

    score: float
    rationale: str
    requires_user_resolution: bool = False


def _normalize_text(text: str) -> str:
    lowered = (text or "").lower()
    replacements = (
        ("don't", "do not"),
        ("doesn't", "does not"),
        ("didn't", "did not"),
        ("can't", "cannot"),
        ("won't", "will not"),
        ("i'm", "i am"),
        ("it's", "it is"),
        ("that's", "that is"),
    )
    for source, target in replacements:
        lowered = lowered.replace(source, target)
    return " ".join(lowered.split())


def _raw_words(text: str) -> set[str]:
    return set(_WORD_RE.findall(_normalize_text(text)))


def _topic_words(text: str) -> set[str]:
    return {word for word in _raw_words(text) if word not in _FRAME_WORDS}


def _polarity(text: str) -> str:
    normalized = _normalize_text(text)
    has_negative = any(pattern in normalized for pattern in _NEGATIVE_PATTERNS)
    has_positive = any(pattern in normalized for pattern in _POSITIVE_PATTERNS)
    if has_negative and not has_positive:
        return "negative"
    if has_positive and not has_negative:
        return "positive"
    if has_negative and has_positive:
        return "negative" if normalized.find("not") >= 0 else "mixed"
    return "neutral"


def _value_phrase(text: str) -> str:
    normalized = _normalize_text(text)
    match = _PREFERENCE_VALUE_RE.search(normalized)
    if not match:
        return ""
    phrase = match.group(1).strip(" .,;:!?")
    phrase = _VALUE_CUT_RE.sub("", phrase).strip(" .,;:!?")
    return phrase


def lexical_similarity(left: str, right: str) -> float:
    """Return normalized sequence similarity between two texts."""
    a = _normalize_text(left)
    b = _normalize_text(right)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def memory_similarity(
    left: MemoryRecord,
    right: MemoryRecord,
    *,
    left_vector: Sequence[float] | None = None,
    right_vector: Sequence[float] | None = None,
    embedder: EmbeddingProvider | None = None,
) -> float:
    """Combine lexical and semantic similarity for duplicate detection."""
    lexical = lexical_similarity(left.content, right.content)
    vector_a = list(left_vector) if left_vector is not None else None
    vector_b = list(right_vector) if right_vector is not None else None
    if embedder is not None:
        if vector_a is None:
            vector_a = embedder.embed(left.content)
        if vector_b is None:
            vector_b = embedder.embed(right.content)
    semantic = 0.0
    if vector_a is not None and vector_b is not None and len(vector_a) == len(vector_b):
        semantic = max(0.0, min(1.0, cosine_similarity(vector_a, vector_b)))
    if not semantic:
        return lexical
    return max(lexical, 0.7 * lexical + 0.3 * semantic)


def find_duplicate_groups(
    records: Sequence[MemoryRecord],
    *,
    threshold: float = 0.92,
    embedder: EmbeddingProvider | None = None,
    vectors: Mapping[str, Sequence[float]] | None = None,
) -> list[dict[str, Any]]:
    """Group near-duplicate memories by similarity and type/project compatibility."""
    vector_map = vectors or {}
    parent: dict[str, str] = {record.id: record.id for record in records}

    def find(item: str) -> str:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(left: str, right: str) -> None:
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[root_right] = root_left

    scores: dict[tuple[str, str], float] = {}
    ordered = list(records)
    for index, first in enumerate(ordered):
        for second in ordered[index + 1 :]:
            if first.memory_type != second.memory_type:
                continue
            if first.project_id != second.project_id:
                continue
            score = memory_similarity(
                first,
                second,
                left_vector=vector_map.get(first.id),
                right_vector=vector_map.get(second.id),
                embedder=embedder,
            )
            if score < threshold:
                continue
            scores[(first.id, second.id)] = score
            union(first.id, second.id)

    grouped: dict[str, list[MemoryRecord]] = {}
    for record in ordered:
        grouped.setdefault(find(record.id), []).append(record)

    results: list[dict[str, Any]] = []
    for members in grouped.values():
        if len(members) < 2:
            continue
        ids = {member.id for member in members}
        group_scores = [
            score
            for (left_id, right_id), score in scores.items()
            if left_id in ids and right_id in ids
        ]
        primary = max(
            members,
            key=lambda item: (
                item.importance,
                item.confidence,
                item.updated_at or item.created_at or datetime.min.replace(tzinfo=UTC),
                item.id,
            ),
        )
        duplicates = [member for member in members if member.id != primary.id]
        results.append(
            {
                "primary_id": primary.id,
                "duplicate_ids": [item.id for item in duplicates],
                "memory_ids": [item.id for item in members],
                "score": round(max(group_scores) if group_scores else threshold, 6),
                "records": members,
            }
        )
    results.sort(key=lambda item: item["score"], reverse=True)
    return results


def merge_duplicate_group(
    members: Sequence[MemoryRecord],
    *,
    primary_id: str | None = None,
) -> dict[str, Any]:
    """Compute merged fields for a duplicate group while preserving content."""
    if not members:
        raise ValueError("Cannot merge an empty memory group")
    primary = max(
        members,
        key=lambda item: (
            item.id == primary_id if primary_id else False,
            item.importance,
            item.confidence,
            item.updated_at or item.created_at or datetime.min.replace(tzinfo=UTC),
        ),
    )
    duplicates = [member for member in members if member.id != primary.id]
    tags: list[str] = []
    structured_data: dict[str, Any] = {}
    metadata: dict[str, Any] = {}
    importance = primary.importance
    confidence = primary.confidence
    for member in [primary, *duplicates]:
        for tag in member.tags:
            if tag not in tags:
                tags.append(tag)
        structured_data.update(member.structured_data)
        metadata.update(member.metadata)
        importance = max(importance, member.importance)
        confidence = max(confidence, member.confidence)
    metadata = dict(metadata)
    metadata["consolidated_from"] = [member.id for member in duplicates]
    metadata["consolidated_at"] = datetime.now(UTC).isoformat()
    return {
        "primary_id": primary.id,
        "duplicate_ids": [member.id for member in duplicates],
        "updates": {
            "tags": tags,
            "structured_data": structured_data,
            "metadata": metadata,
            "importance": min(1.0, importance),
            "confidence": min(1.0, confidence),
            "summary": primary.summary or primary.content[:160],
        },
        "sources": [
            {
                "source_memory_id": duplicate.id,
                "content": duplicate.content,
                "source_type": duplicate.source_type,
                "project_id": duplicate.project_id,
            }
            for duplicate in duplicates
        ],
    }


def detect_contradiction(
    left: MemoryRecord,
    right: MemoryRecord,
    *,
    threshold: float = 0.55,
    importance_threshold: float = 0.6,
    left_vector: Sequence[float] | None = None,
    right_vector: Sequence[float] | None = None,
    embedder: EmbeddingProvider | None = None,
) -> ContradictionMatch | None:
    """Detect likely contradiction between two memory statements.

    The detector is intentionally conservative: it only flags explicit polarity
    conflicts, reversed preferences (``X over Y`` vs ``Y over X``), or differing
    values for a shared subject/frame. It never edits memories; callers decide
    whether user resolution is required.
    """
    if left.id == right.id:
        return None
    if left.memory_type != right.memory_type:
        if "personal" not in (left.memory_type, right.memory_type):
            return None
        if "semantic" not in (left.memory_type, right.memory_type):
            return None
    left_text = _normalize_text(left.content)
    right_text = _normalize_text(right.content)
    if not left_text or not right_text:
        return None

    similarity = memory_similarity(
        left,
        right,
        left_vector=left_vector,
        right_vector=right_vector,
        embedder=embedder,
    )
    if similarity < threshold:
        return None

    topic_left = _topic_words(left.content)
    topic_right = _topic_words(right.content)
    common_topics = topic_left & topic_right
    if not common_topics:
        return None

    requires = max(left.importance, right.importance) >= importance_threshold
    score = round(similarity, 6)

    # Reversed explicit preference order: "tabs over spaces" vs "spaces over tabs".
    left_order = _PREFER_OVER_RE.search(left_text)
    right_order = _PREFER_OVER_RE.search(right_text)
    if left_order and right_order:
        left_pair = (left_order.group(1).lower(), left_order.group(2).lower())
        right_pair = (right_order.group(1).lower(), right_order.group(2).lower())
        if left_pair == (right_pair[1], right_pair[0]):
            return ContradictionMatch(
                score=score,
                rationale="Reversed preference ordering between the two memories.",
                requires_user_resolution=requires,
            )

    # Opposite polarity on shared topic (e.g. prefer/use vs dislike/do not use).
    left_polarity = _polarity(left.content)
    right_polarity = _polarity(right.content)
    if {left_polarity, right_polarity} == {"positive", "negative"}:
        return ContradictionMatch(
            score=score,
            rationale="Opposite preference/affirmation polarity on the same topic.",
            requires_user_resolution=requires,
        )

    # Different values for the same explicit frame.
    left_value = _value_phrase(left.content)
    right_value = _value_phrase(right.content)
    if left_value and right_value:
        left_value_words = _raw_words(left_value) - _FRAME_WORDS
        right_value_words = _raw_words(right_value) - _FRAME_WORDS
        if left_value == right_value or left_value_words <= right_value_words or right_value_words <= left_value_words:
            return None
        value_overlap = left_value_words & right_value_words
        subject_common = common_topics - (left_value_words | right_value_words)
        shared_tail = any(
            len(word) >= 3 and word not in _FRAME_WORDS for word in value_overlap
        )
        if subject_common or (shared_tail and left_value_words != right_value_words):
            return ContradictionMatch(
                score=score,
                rationale=(
                    "Conflicting values for a shared subject "
                    f"('{left_value}' vs '{right_value}')."
                ),
                requires_user_resolution=requires,
            )

    # Opposite polarity phrases even without value extraction (e.g. always/never).
    if left_polarity != right_polarity and left_polarity in ("positive", "negative") and right_polarity in (
        "positive",
        "negative",
    ):
        return ContradictionMatch(
            score=score,
            rationale="Conflicting preference polarity.",
            requires_user_resolution=requires,
        )
    return None


def detect_contradictions(
    records: Sequence[MemoryRecord],
    *,
    threshold: float = 0.55,
    importance_threshold: float = 0.6,
    embedder: EmbeddingProvider | None = None,
    vectors: Mapping[str, Sequence[float]] | None = None,
) -> list[dict[str, Any]]:
    """Find contradiction pairs among candidate memories."""
    vector_map = vectors or {}
    ordered = list(records)
    results: list[dict[str, Any]] = []
    for index, first in enumerate(ordered):
        for second in ordered[index + 1 :]:
            match = detect_contradiction(
                first,
                second,
                threshold=threshold,
                importance_threshold=importance_threshold,
                left_vector=vector_map.get(first.id),
                right_vector=vector_map.get(second.id),
                embedder=embedder,
            )
            if match is None:
                continue
            results.append(
                {
                    "source_memory_id": first.id,
                    "target_memory_id": second.id,
                    "score": match.score,
                    "rationale": match.rationale,
                    "requires_user_resolution": match.requires_user_resolution,
                    "left": first,
                    "right": second,
                }
            )
    results.sort(key=lambda item: item["score"], reverse=True)
    return results


def find_expired_ids(
    records: Sequence[MemoryRecord],
    *,
    now: datetime | None = None,
) -> list[str]:
    """Return IDs of active memories whose expiration timestamp has passed."""
    reference = now or datetime.now(UTC)
    expired: list[str] = []
    for record in records:
        if record.status != "active" or record.expiration_at is None:
            continue
        reference_for_record = reference
        if record.expiration_at.tzinfo is None:
            reference_for_record = reference.replace(tzinfo=None)
        if record.expiration_at <= reference_for_record:
            expired.append(record.id)
    return expired


def keywords_for(text: str) -> list[str]:
    """Convenience tokenizer re-export used by tests and manager."""
    return tokenize(text)
