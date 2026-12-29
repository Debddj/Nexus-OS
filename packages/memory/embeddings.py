"""Deterministic local embeddings and vector helpers for Nexus OS memory."""

from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol

_TOKEN_RE = re.compile(r"[a-z0-9]+")

STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "he",
        "her",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "she",
        "should",
        "so",
        "some",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "to",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "would",
        "you",
        "your",
    }
)

_SYNONYMS: dict[str, str] = {
    "postgresql": "postgres",
    "psql": "postgres",
    "pgvector": "vector",
    "js": "javascript",
    "ts": "typescript",
    "py": "python",
    "k8s": "kubernetes",
    "auth": "authentication",
    "authn": "authentication",
    "authz": "authorization",
    "db": "database",
    "repo": "repository",
    "docs": "documentation",
    "prefs": "preferences",
    "preference": "preferences",
    "prefers": "preferences",
    "api": "endpoint",
    "apis": "endpoint",
    "endpoints": "endpoint",
    "mistake": "error",
    "bug": "error",
    "failure": "error",
    "failed": "error",
    "fix": "resolution",
    "fixed": "resolution",
}


def normalize_token(token: str) -> str:
    """Normalize a single token for lexical and vector matching."""
    lowered = token.lower()
    lowered = _SYNONYMS.get(lowered, lowered)
    if len(lowered) > 4 and lowered.endswith("ies"):
        lowered = lowered[:-3] + "y"
    elif len(lowered) > 4 and lowered.endswith("ing"):
        lowered = lowered[:-3]
    elif len(lowered) > 3 and lowered.endswith("ed"):
        lowered = lowered[:-2]
    elif len(lowered) > 3 and lowered.endswith("s") and not lowered.endswith("ss"):
        lowered = lowered[:-1]
    return lowered


def tokenize(text: str, *, remove_stopwords: bool = True) -> list[str]:
    """Extract normalized tokens from free text."""
    tokens: list[str] = []
    for raw in _TOKEN_RE.findall((text or "").lower()):
        if remove_stopwords and raw in STOPWORDS:
            continue
        normalized = normalize_token(raw)
        if not normalized or (remove_stopwords and normalized in STOPWORDS):
            continue
        tokens.append(normalized)
    return tokens


class EmbeddingProvider(Protocol):
    """Protocol for memory embedding providers."""

    model: str
    dimensions: int

    def embed(self, text: str) -> list[float]:  # pragma: no cover - protocol
        ...


def _hash_bucket(feature: str, dimensions: int) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    value = int.from_bytes(digest, "big")
    bucket = value % dimensions
    sign = 1.0 if (value >> 63) & 1 else -1.0
    return bucket, sign


class HashingEmbeddingProvider:
    """Offline deterministic hashed embedding provider.

    The provider is intentionally independent of external services so memory
    retrieval works in tests, local mode, and while providers are unavailable.
    PostgreSQL deployments additionally persist vectors in pgvector-compatible
    form and may swap in a hosted embedding provider later.
    """

    def __init__(self, dimensions: int = 256, model: str = "nexus-hash-v1") -> None:
        if dimensions < 16:
            raise ValueError("Embedding dimensions must be at least 16")
        self.dimensions = int(dimensions)
        self.model = model

    def embed(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        tokens = tokenize(text)
        if not tokens:
            return vector
        features: list[tuple[str, float]] = []
        for index, token in enumerate(tokens):
            features.append((f"tok:{token}", 1.0))
            if len(token) >= 4:
                for offset in range(0, max(0, len(token) - 3)):
                    gram = token[offset : offset + 4]
                    features.append((f"char:{gram}", 0.2))
            if index + 1 < len(tokens):
                features.append((f"bi:{token}_{tokens[index + 1]}", 0.35))
        for feature, weight in features:
            bucket, sign = _hash_bucket(feature, self.dimensions)
            vector[bucket] += sign * weight
        norm = math.sqrt(sum(component * component for component in vector))
        if norm > 0:
            vector = [component / norm for component in vector]
        return vector


def cosine_similarity(left: list[float], right: list[float]) -> float:
    """Compute cosine similarity between two equal-length vectors."""
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=False))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return max(-1.0, min(1.0, dot / (left_norm * right_norm)))


def format_pgvector_literal(vector: list[float]) -> str:
    """Format a vector for pgvector text input (e.g. ``[0.1,0.2]``)."""
    return "[" + ",".join(f"{value:.8f}" for value in vector) + "]"


PGVECTOR_EXTENSION_SQL = "CREATE EXTENSION IF NOT EXISTS vector;"
