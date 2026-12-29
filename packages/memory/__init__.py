"""Nexus OS — Personalised memory and knowledge management package.

This package is independent of individual agents. It provides typed memory
models, deterministic embedding and extraction helpers, hybrid semantic/keyword
retrieval, duplicate/contradiction consolidation, a repository protocol, and the
:class:`MemoryManager` orchestration facade introduced in Phase 7.
"""

from __future__ import annotations

from .classification import (
    MemoryExtractor,
    build_procedural_candidate,
    classify_memory,
    detect_project_memory_kind,
    estimate_confidence,
    estimate_importance,
    project_knowledge_to_candidates,
    split_sentences,
)
from .consolidation import (
    ContradictionMatch,
    detect_contradiction,
    detect_contradictions,
    find_duplicate_groups,
    find_expired_ids,
    lexical_similarity,
    memory_similarity,
    merge_duplicate_group,
)
from .embeddings import (
    PGVECTOR_EXTENSION_SQL,
    EmbeddingProvider,
    HashingEmbeddingProvider,
    cosine_similarity,
    format_pgvector_literal,
    tokenize,
)
from .manager import MemoryManager
from .models import (
    MEMORY_TYPES,
    VALID_APPROVAL_STATUSES,
    VALID_MEMORY_STATUSES,
    VALID_RELATIONSHIP_TYPES,
    VALID_SOURCE_TYPES,
    ConsolidationReport,
    MemoryAccessEvent,
    MemoryCandidate,
    MemoryRecord,
    MemoryRelationshipRecord,
    MemorySearchHit,
    MemorySearchQuery,
    MemorySettings,
    MemorySource,
    MemoryType,
    TaskAnalysis,
    clamp_float,
    normalize_memory_type,
)
from .repository import InMemoryMemoryRepository, MemoryRepository
from .retrieval import (
    analyze_task,
    combine_scores,
    keyword_match_score,
    rank_memories,
    semantic_similarity,
    serialize_context_memories,
)

__all__ = [
    "MEMORY_TYPES",
    "PGVECTOR_EXTENSION_SQL",
    "VALID_APPROVAL_STATUSES",
    "VALID_MEMORY_STATUSES",
    "VALID_RELATIONSHIP_TYPES",
    "VALID_SOURCE_TYPES",
    "ConsolidationReport",
    "ContradictionMatch",
    "EmbeddingProvider",
    "HashingEmbeddingProvider",
    "InMemoryMemoryRepository",
    "MemoryAccessEvent",
    "MemoryCandidate",
    "MemoryExtractor",
    "MemoryManager",
    "MemoryRecord",
    "MemoryRelationshipRecord",
    "MemoryRepository",
    "MemorySearchHit",
    "MemorySearchQuery",
    "MemorySettings",
    "MemorySource",
    "MemoryType",
    "TaskAnalysis",
    "analyze_task",
    "build_procedural_candidate",
    "clamp_float",
    "classify_memory",
    "combine_scores",
    "cosine_similarity",
    "detect_contradiction",
    "detect_contradictions",
    "detect_project_memory_kind",
    "estimate_confidence",
    "estimate_importance",
    "find_duplicate_groups",
    "find_expired_ids",
    "format_pgvector_literal",
    "keyword_match_score",
    "lexical_similarity",
    "memory_similarity",
    "merge_duplicate_group",
    "normalize_memory_type",
    "project_knowledge_to_candidates",
    "rank_memories",
    "semantic_similarity",
    "serialize_context_memories",
    "split_sentences",
    "tokenize",
]
