"""Memory Manager: extraction, storage, hybrid retrieval, and consolidation."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from .classification import (
    MemoryExtractor,
    classify_memory,
    detect_project_memory_kind,
    estimate_confidence,
    estimate_importance,
    project_knowledge_to_candidates,
)
from .consolidation import (
    detect_contradiction,
    detect_contradictions,
    find_duplicate_groups,
    find_expired_ids,
    memory_similarity,
    merge_duplicate_group,
)
from .embeddings import EmbeddingProvider, HashingEmbeddingProvider
from .models import (
    ConsolidationReport,
    MemoryAccessEvent,
    MemoryCandidate,
    MemoryRecord,
    MemoryRelationshipRecord,
    MemorySearchHit,
    MemorySearchQuery,
    MemorySettings,
    MemorySource,
    clamp_float,
    normalize_memory_type,
)
from .repository import MemoryRepository
from .retrieval import analyze_task, rank_memories, serialize_context_memories

_TRUSTED_APPROVAL_SOURCES = frozenset({"user", "project", "workflow"})
_ALLOWED_UPDATE_FIELDS = frozenset(
    {
        "content",
        "memory_type",
        "summary",
        "structured_data",
        "source_type",
        "source_id",
        "project_id",
        "scope",
        "tags",
        "importance",
        "confidence",
        "status",
        "approval_status",
        "expiration_at",
        "metadata",
    }
)


def _new_id() -> str:
    return str(uuid.uuid4())


def _coerce_datetime(value: Any) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    if isinstance(value, str) and value.strip():
        candidate = value.strip().replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(candidate)
        except ValueError:
            return None
    return None


def _is_verified_procedural(structured_data: Mapping[str, Any]) -> bool:
    tested = structured_data.get("tested") is True or structured_data.get("verified") is True
    evidence = structured_data.get("verification_evidence") or structured_data.get(
        "test_evidence"
    )
    return bool(tested and str(evidence or "").strip())


class MemoryManager:
    """Coordinates memory extraction, persistence, retrieval, and consolidation.

    The manager is independent of individual agents and works against any
    repository implementing the ``MemoryRepository`` protocol.
    """

    def __init__(
        self,
        repository: MemoryRepository,
        *,
        embedder: EmbeddingProvider | None = None,
        extractor: MemoryExtractor | None = None,
    ) -> None:
        self.repository = repository
        self.embedder = embedder or HashingEmbeddingProvider()
        self.extractor = extractor or MemoryExtractor()

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------
    async def get_settings(self, owner_id: str | None = None) -> MemorySettings:
        raw = await self.repository.get_memory_settings(owner_id)
        return MemorySettings.from_dict(raw)

    async def update_settings(
        self,
        updates: Mapping[str, Any],
        *,
        owner_id: str | None = None,
    ) -> MemorySettings:
        current = await self.get_settings(owner_id)
        merged = current.to_dict()
        allowed = set(merged.keys())
        for key, value in updates.items():
            if key in allowed and value is not None:
                merged[key] = value
        next_settings = MemorySettings.from_dict(merged)
        await self.repository.save_memory_settings(owner_id, next_settings.to_dict())
        return next_settings

    # ------------------------------------------------------------------
    # Creation and persistence
    # ------------------------------------------------------------------
    async def _store_embedding(self, memory_id: str, content: str, owner_id: str | None) -> None:
        vector = self.embedder.embed(content)
        await self.repository.upsert_embedding(
            memory_id,
            vector,
            model=self.embedder.model,
            dimensions=self.embedder.dimensions,
            owner_id=owner_id,
        )

    async def create_memory(
        self,
        *,
        content: str,
        memory_type: str | None = None,
        tags: Sequence[str] | None = None,
        project_id: str | None = None,
        scope: str | None = None,
        source_type: str = "user",
        source_id: str | None = None,
        importance: float | None = None,
        confidence: float | None = None,
        summary: str = "",
        structured_data: Mapping[str, Any] | None = None,
        metadata: Mapping[str, Any] | None = None,
        expiration_at: datetime | str | None = None,
        owner_id: str | None = None,
        approval_status: str = "approved",
        status: str = "active",
        title: str = "",
        excerpt: str = "",
        reason: str = "",
        memory_id: str | None = None,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
    ) -> MemoryRecord:
        cleaned_content = " ".join(str(content or "").split()).strip()
        if not cleaned_content:
            raise ValueError("Memory content cannot be empty")

        if memory_type:
            resolved_type = normalize_memory_type(memory_type)
        else:
            resolved_type = classify_memory(
                cleaned_content,
                project_id=project_id,
                source_type=source_type,
            )

        structured = dict(structured_data or {})
        meta = dict(metadata or {})
        if resolved_type == "project" and not structured.get("project_memory_kind"):
            structured["project_memory_kind"] = detect_project_memory_kind(cleaned_content)
        if resolved_type == "procedural" and not _is_verified_procedural(structured):
            raise ValueError(
                "Procedural memories require a tested workflow with verification evidence"
            )

        resolved_scope = scope
        if not resolved_scope:
            resolved_scope = "project" if project_id and resolved_type == "project" else "personal"
        clean_tags: list[str] = []
        for tag in tags or []:
            text = str(tag).strip()
            if text and text not in clean_tags:
                clean_tags.append(text)
        if not clean_tags:
            clean_tags = [resolved_type]
        if resolved_type == "procedural" and "verified" not in clean_tags:
            clean_tags.append("verified")

        resolved_importance = (
            estimate_importance(cleaned_content, resolved_type)
            if importance is None
            else clamp_float(importance, estimate_importance(cleaned_content, resolved_type))
        )
        resolved_confidence = (
            estimate_confidence(cleaned_content, resolved_type)
            if confidence is None
            else clamp_float(confidence, estimate_confidence(cleaned_content, resolved_type))
        )
        if reason and "reason" not in meta:
            meta["reason"] = reason
        if resolved_type == "procedural":
            meta.setdefault("tested", True)
            meta.setdefault(
                "verification_evidence",
                structured.get("verification_evidence") or structured.get("test_evidence"),
            )

        now = datetime.now(UTC)
        record = MemoryRecord(
            id=memory_id or _new_id(),
            content=cleaned_content,
            memory_type=resolved_type,
            metadata=meta,
            summary=summary or cleaned_content[:160],
            structured_data=structured,
            source_type=source_type,
            source_id=source_id,
            project_id=project_id,
            scope=resolved_scope,
            tags=clean_tags,
            importance=resolved_importance,
            confidence=resolved_confidence,
            status=status,
            approval_status=approval_status,
            expiration_at=_coerce_datetime(expiration_at),
            owner_id=owner_id,
            created_at=created_at,
            updated_at=updated_at,
        )
        stored = await self.repository.create_memory(record)
        await self.repository.add_source(
            MemorySource(
                id=_new_id(),
                memory_id=stored.id,
                source_type=source_type,
                source_id=source_id,
                title=title or f"{resolved_type.title()} memory",
                excerpt=excerpt or stored.content[:400],
                occurred_at=now,
                metadata={"reason": reason or meta.get("reason", ""), "tags": list(clean_tags)},
                owner_id=owner_id,
            )
        )
        await self._store_embedding(stored.id, stored.content, owner_id)
        return stored

    async def ingest_candidates(
        self,
        candidates: Sequence[MemoryCandidate | Mapping[str, Any]],
        *,
        owner_id: str | None = None,
        project_id: str | None = None,
        run_consolidation: bool | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Apply extraction policy, deduplicate, persist, and optionally consolidate."""
        settings = await self.get_settings(owner_id)
        result: dict[str, Any] = {
            "created": [],
            "approved": [],
            "pending": [],
            "duplicates": [],
            "skipped": [],
            "contradictions": [],
        }
        normalized_candidates = [
            self._coerce_candidate(candidate) for candidate in candidates
        ]
        if not settings.auto_capture_enabled and not force:
            result["skipped"] = [
                {"content": candidate.content, "reason": "auto_capture_disabled"}
                for candidate in normalized_candidates
                if candidate.content
            ]
            return result

        existing = await self.repository.list_memories(
            owner_id=owner_id,
            statuses=["active", "pending_approval"],
            limit=1000,
        )
        existing_vectors = await self.repository.get_embeddings(
            [record.id for record in existing], model=self.embedder.model
        )

        for candidate in normalized_candidates:
            if not candidate.content:
                continue
            memory_type = normalize_memory_type(candidate.memory_type)
            if memory_type not in settings.auto_capture_types:
                result["skipped"].append(
                    {"content": candidate.content, "reason": "type_disabled"}
                )
                continue
            if memory_type == "procedural" and not _is_verified_procedural(
                candidate.structured_data
            ):
                result["skipped"].append(
                    {"content": candidate.content, "reason": "unverified_procedural"}
                )
                continue
            if candidate.confidence < settings.min_confidence:
                result["skipped"].append(
                    {
                        "content": candidate.content,
                        "reason": "low_confidence",
                        "confidence": candidate.confidence,
                    }
                )
                continue

            resolved_project = candidate.project_id or project_id
            resolved_scope = candidate.scope
            if memory_type == "project" and resolved_project and resolved_scope == "personal":
                resolved_scope = "project"

            probe = MemoryRecord(
                id="__candidate__",
                content=candidate.content,
                memory_type=memory_type,
                project_id=resolved_project,
            )
            duplicate_of: MemoryRecord | None = None
            duplicate_score = 0.0
            for record in existing:
                if record.memory_type != memory_type or record.project_id != resolved_project:
                    continue
                score = memory_similarity(
                    probe,
                    record,
                    right_vector=existing_vectors.get(record.id),
                    embedder=self.embedder,
                )
                if score >= settings.duplicate_threshold:
                    duplicate_of = record
                    duplicate_score = score
                    break
            if duplicate_of is not None:
                await self._attach_source(duplicate_of.id, candidate, owner_id=owner_id)
                updates: dict[str, Any] = {
                    "importance": max(duplicate_of.importance, candidate.importance),
                    "confidence": max(duplicate_of.confidence, candidate.confidence),
                    "metadata": {
                        **duplicate_of.metadata,
                        "reinforced_count": int(duplicate_of.metadata.get("reinforced_count", 0)) + 1,
                        "last_reinforced_at": datetime.now(UTC).isoformat(),
                    },
                }
                updated = await self.repository.update_memory(
                    duplicate_of.id, updates, owner_id=owner_id
                )
                if updated is not None:
                    index = existing.index(duplicate_of)
                    existing[index] = updated
                result["duplicates"].append(
                    {
                        "existing_id": duplicate_of.id,
                        "content": candidate.content,
                        "score": round(duplicate_score, 6),
                        "reason": "duplicate",
                    }
                )
                continue

            explicit_user_statement = (
                candidate.source_type in ("conversation", "user")
                and (
                    candidate.reason == "explicit"
                    or candidate.metadata.get("reason") == "explicit"
                )
            )
            trusted = (
                candidate.source_type in _TRUSTED_APPROVAL_SOURCES
                or explicit_user_statement
                or (
                    memory_type == "procedural"
                    and _is_verified_procedural(candidate.structured_data)
                )
            )
            needs_approval = (
                settings.approval_required
                and candidate.importance >= settings.approval_importance_threshold
                and not trusted
            )
            status = "pending_approval" if needs_approval else "active"
            approval_status = (
                "pending"
                if needs_approval
                else ("approved" if candidate.source_type == "user" else "auto")
            )
            stored = await self.create_memory(
                content=candidate.content,
                memory_type=memory_type,
                tags=candidate.tags,
                project_id=resolved_project,
                scope=resolved_scope,
                source_type=candidate.source_type,
                source_id=candidate.source_id,
                importance=candidate.importance,
                confidence=candidate.confidence,
                summary=candidate.summary,
                structured_data=candidate.structured_data,
                metadata=candidate.metadata,
                expiration_at=candidate.expiration_at,
                owner_id=owner_id,
                approval_status=approval_status,
                status=status,
                title=candidate.title,
                excerpt=candidate.excerpt,
                reason=candidate.reason,
            )
            if needs_approval:
                result["pending"].append(stored)
            else:
                result["created"].append(stored)
                result["approved"].append(stored)

            vectors_for_conflicts = dict(existing_vectors)
            vectors_for_conflicts[stored.id] = self.embedder.embed(stored.content)
            for other in existing:
                if other.memory_type != stored.memory_type:
                    if "personal" not in (stored.memory_type, other.memory_type):
                        continue
                    if "semantic" not in (stored.memory_type, other.memory_type):
                        continue
                match = detect_contradiction(
                    stored,
                    other,
                    threshold=settings.contradiction_threshold,
                    importance_threshold=settings.contradiction_importance_threshold,
                    left_vector=vectors_for_conflicts.get(stored.id),
                    right_vector=existing_vectors.get(other.id),
                )
                if match is None:
                    continue
                relationship = await self._create_contradiction_relationship(
                    stored,
                    other,
                    score=match.score,
                    rationale=match.rationale,
                    requires_user_resolution=match.requires_user_resolution,
                    owner_id=owner_id,
                )
                result["contradictions"].append(
                    self._contradiction_entry(relationship, stored, other)
                )
            existing.append(stored)
            existing_vectors[stored.id] = vectors_for_conflicts[stored.id]

        should_consolidate = (
            settings.consolidation_enabled
            if run_consolidation is None
            else bool(run_consolidation)
        )
        if should_consolidate:
            report = await self.consolidate(owner_id=owner_id, apply=True, settings=settings)
            result["consolidation"] = report.to_dict()
        return result

    @staticmethod
    def _coerce_candidate(candidate: MemoryCandidate | Mapping[str, Any]) -> MemoryCandidate:
        if isinstance(candidate, MemoryCandidate):
            return candidate
        payload = dict(candidate)
        if "memory_type" not in payload and "type" in payload:
            payload["memory_type"] = payload.pop("type")
        allowed = {
            "content",
            "memory_type",
            "importance",
            "confidence",
            "summary",
            "structured_data",
            "tags",
            "project_id",
            "scope",
            "source_type",
            "source_id",
            "expiration_at",
            "metadata",
            "title",
            "excerpt",
            "reason",
        }
        filtered = {key: value for key, value in payload.items() if key in allowed}
        filtered["structured_data"] = filtered.get("structured_data") or {}
        filtered["metadata"] = filtered.get("metadata") or {}
        filtered["tags"] = filtered.get("tags") or []
        return MemoryCandidate(**filtered)

    async def _attach_source(
        self,
        memory_id: str,
        candidate: MemoryCandidate,
        *,
        owner_id: str | None,
    ) -> None:
        await self.repository.add_source(
            MemorySource(
                id=_new_id(),
                memory_id=memory_id,
                source_type=candidate.source_type,
                source_id=candidate.source_id,
                title=candidate.title or f"{candidate.memory_type.title()} source",
                excerpt=candidate.excerpt or candidate.content[:400],
                occurred_at=datetime.now(UTC),
                metadata={
                    "reason": candidate.reason,
                    "candidate": candidate.to_dict(),
                },
                owner_id=owner_id,
            )
        )

    async def _create_contradiction_relationship(
        self,
        first: MemoryRecord,
        second: MemoryRecord,
        *,
        score: float,
        rationale: str,
        requires_user_resolution: bool,
        owner_id: str | None,
    ) -> MemoryRelationshipRecord:
        return await self.repository.add_relationship(
            MemoryRelationshipRecord(
                id=_new_id(),
                source_memory_id=first.id,
                target_memory_id=second.id,
                relationship_type="contradicts",
                confidence=round(score, 6),
                rationale=rationale,
                metadata={
                    "requires_user_resolution": bool(requires_user_resolution),
                    "score": round(score, 6),
                },
                status="pending" if requires_user_resolution else "active",
                owner_id=owner_id,
            )
        )

    @staticmethod
    def _contradiction_entry(
        relationship: MemoryRelationshipRecord,
        first: MemoryRecord,
        second: MemoryRecord,
    ) -> dict[str, Any]:
        return {
            "relationship_id": relationship.id,
            "source_memory_id": first.id,
            "target_memory_id": second.id,
            "source_content": first.content,
            "target_content": second.content,
            "source_type": first.memory_type,
            "target_type": second.memory_type,
            "score": relationship.confidence,
            "rationale": relationship.rationale,
            "requires_user_resolution": bool(
                relationship.metadata.get("requires_user_resolution")
            ),
            "status": relationship.status,
        }

    async def ingest_conversation(
        self,
        messages: Sequence[Mapping[str, Any] | tuple[str, str] | str],
        *,
        owner_id: str | None = None,
        conversation_id: str | None = None,
        project_id: str | None = None,
        source_id: str | None = None,
        max_items: int | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        settings = await self.get_settings(owner_id)
        candidates = self.extractor.extract_from_conversation(
            messages,
            source_id=source_id or conversation_id,
            project_id=project_id,
            max_items=max_items or settings.max_memories_per_extraction,
        )
        return await self.ingest_candidates(
            candidates,
            owner_id=owner_id,
            project_id=project_id,
            force=force,
        )

    async def ingest_task(
        self,
        task: Mapping[str, Any],
        *,
        owner_id: str | None = None,
        project_id: str | None = None,
        verified: bool | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        settings = await self.get_settings(owner_id)
        candidates = self.extractor.extract_from_task(
            task,
            project_id=project_id,
            verified=verified,
            max_items=settings.max_memories_per_extraction,
        )
        return await self.ingest_candidates(
            candidates,
            owner_id=owner_id,
            project_id=project_id,
            force=force,
        )

    async def ingest_project_knowledge(
        self,
        knowledge: Mapping[str, Any],
        *,
        project_id: str,
        owner_id: str | None = None,
        source_id: str | None = None,
    ) -> dict[str, Any]:
        candidates = project_knowledge_to_candidates(
            knowledge,
            project_id=project_id,
            source_id=source_id,
            source_type="project",
        )
        return await self.ingest_candidates(
            candidates,
            owner_id=owner_id,
            project_id=project_id,
        )

    # ------------------------------------------------------------------
    # Read / update / delete / approval
    # ------------------------------------------------------------------
    async def get_memory(
        self, memory_id: str, *, owner_id: str | None = None
    ) -> MemoryRecord | None:
        return await self.repository.get_memory(memory_id, owner_id=owner_id)

    async def list_memories(
        self,
        *,
        owner_id: str | None = None,
        memory_type: str | None = None,
        project_id: str | None = None,
        scope: str | None = None,
        statuses: list[str] | None = None,
        tags: list[str] | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> list[MemoryRecord]:
        normalized_type = normalize_memory_type(memory_type, default="") if memory_type else None
        return await self.repository.list_memories(
            owner_id=owner_id,
            memory_type=normalized_type or None,
            project_id=project_id,
            scope=scope,
            statuses=statuses,
            tags=tags,
            limit=limit,
            offset=offset,
        )

    async def list_pending(self, *, owner_id: str | None = None) -> list[MemoryRecord]:
        records = await self.repository.list_memories(
            owner_id=owner_id,
            statuses=["pending_approval"],
            limit=500,
        )
        return [record for record in records if record.approval_status == "pending"]

    async def update_memory(
        self,
        memory_id: str,
        updates: Mapping[str, Any],
        *,
        owner_id: str | None = None,
    ) -> MemoryRecord | None:
        existing = await self.repository.get_memory(memory_id, owner_id=owner_id)
        if existing is None:
            return None
        payload: dict[str, Any] = {}
        for key, value in updates.items():
            if key == "type":
                key = "memory_type"
            if key not in _ALLOWED_UPDATE_FIELDS:
                continue
            if key in ("content", "memory_type", "status", "scope", "approval_status") and value is None:
                continue
            if key == "content":
                cleaned = " ".join(str(value).split()).strip()
                if not cleaned:
                    continue
                payload["content"] = cleaned
            elif key == "memory_type":
                payload["memory_type"] = normalize_memory_type(str(value))
            elif key == "tags":
                payload["tags"] = list(dict.fromkeys(str(tag) for tag in (value or []) if str(tag)))
            elif key == "importance":
                payload["importance"] = clamp_float(value, existing.importance)
            elif key == "confidence":
                payload["confidence"] = clamp_float(value, existing.confidence)
            elif key in ("metadata", "structured_data"):
                payload[key] = dict(value or {})
            elif key == "expiration_at":
                payload[key] = _coerce_datetime(value)
            else:
                payload[key] = value

        next_type = payload.get("memory_type", existing.memory_type)
        next_structured = payload.get("structured_data", existing.structured_data)
        if next_type == "procedural" and not _is_verified_procedural(next_structured):
            raise ValueError(
                "Procedural memories require a tested workflow with verification evidence"
            )
        if next_type == "project" and not next_structured.get("project_memory_kind"):
            next_structured = dict(next_structured)
            next_structured["project_memory_kind"] = detect_project_memory_kind(
                payload.get("content", existing.content)
            )
            payload["structured_data"] = next_structured

        updated = await self.repository.update_memory(memory_id, payload, owner_id=owner_id)
        if updated is None:
            return None
        if any(key in payload for key in ("content", "memory_type")):
            await self._store_embedding(updated.id, self._embedding_text(updated), owner_id)
        return updated

    @staticmethod
    def _embedding_text(record: MemoryRecord) -> str:
        parts = [record.content, record.summary, " ".join(record.tags)]
        kind = record.structured_data.get("project_memory_kind")
        if kind:
            parts.append(str(kind))
        return " ".join(part for part in parts if part)

    async def delete_memory(self, memory_id: str, *, owner_id: str | None = None) -> bool:
        return await self.repository.delete_memory(memory_id, owner_id=owner_id)

    async def approve_memory(
        self, memory_id: str, *, owner_id: str | None = None
    ) -> MemoryRecord | None:
        return await self.repository.update_memory(
            memory_id,
            {"status": "active", "approval_status": "approved"},
            owner_id=owner_id,
        )

    async def reject_memory(
        self, memory_id: str, *, owner_id: str | None = None
    ) -> MemoryRecord | None:
        return await self.repository.update_memory(
            memory_id,
            {"status": "rejected", "approval_status": "rejected"},
            owner_id=owner_id,
        )

    async def get_sources(self, memory_id: str) -> list[MemorySource]:
        return await self.repository.list_sources(memory_id)

    async def get_relationships(self, memory_id: str) -> list[MemoryRelationshipRecord]:
        return await self.repository.list_relationships(memory_id)

    async def get_access_logs(
        self, memory_id: str, *, limit: int = 50
    ) -> list[MemoryAccessEvent]:
        return await self.repository.list_access_logs(memory_id, limit=limit)

    # ------------------------------------------------------------------
    # Retrieval
    # ------------------------------------------------------------------
    async def search(
        self,
        query: str | MemorySearchQuery = "",
        *,
        owner_id: str | None = None,
        memory_type: str | None = None,
        project_id: str | None = None,
        project_ids: list[str | None] | None = None,
        scope: str | None = None,
        scopes: list[str] | None = None,
        tags: list[str] | None = None,
        statuses: list[str] | None = None,
        limit: int = 10,
        offset: int = 0,
        include_pending: bool = False,
        min_score: float | None = None,
        record_access: bool | None = None,
        now: datetime | None = None,
    ) -> list[MemorySearchHit]:
        if isinstance(query, MemorySearchQuery):
            search_query = query
        else:
            search_query = MemorySearchQuery(
                query=query or "",
                memory_type=memory_type,
                project_id=project_id,
                project_ids=project_ids,
                scope=scope,
                scopes=scopes,
                tags=list(tags or []),
                statuses=statuses,
                limit=limit,
                offset=offset,
                include_pending=include_pending,
                min_score=min_score,
                record_access=record_access,
            )
        reference_now = now or datetime.now(UTC)
        candidates = await self.repository.list_memories(
            owner_id=owner_id,
            memory_type=search_query.memory_type,
            project_id=search_query.project_id,
            project_ids=search_query.project_ids,
            scope=search_query.scope,
            statuses=search_query.statuses,
            tags=search_query.tags,
            limit=1000,
            offset=0,
        )
        if search_query.scopes:
            allowed_scopes = set(search_query.scopes)
            candidates = [item for item in candidates if item.scope in allowed_scopes]

        # Exclude and lazily mark expired memories as outdated.
        filtered: list[MemoryRecord] = []
        for record in candidates:
            if record.status == "active" and record.is_expired(reference_now):
                updated = await self.repository.update_memory(
                    record.id,
                    {
                        "status": "outdated",
                        "metadata": {**record.metadata, "outdated_reason": "expired"},
                    },
                    owner_id=owner_id,
                )
                if updated is not None:
                    continue
            filtered.append(record)
        candidates = filtered

        vectors = await self.repository.get_embeddings(
            [record.id for record in candidates], model=self.embedder.model
        )
        for record in candidates:
            if record.id in vectors:
                continue
            vector = self.embedder.embed(self._embedding_text(record))
            vectors[record.id] = vector
            await self.repository.upsert_embedding(
                record.id,
                vector,
                model=self.embedder.model,
                dimensions=self.embedder.dimensions,
                owner_id=owner_id,
            )
        query_vector = self.embedder.embed(search_query.query)
        hits = rank_memories(
            search_query.query,
            candidates,
            query_vector=query_vector,
            record_vectors=vectors,
            embedder=self.embedder,
            limit=search_query.limit,
            offset=search_query.offset,
            min_score=search_query.min_score,
            now=reference_now,
        )

        should_log = (
            search_query.record_access
            if search_query.record_access is not None
            else bool(search_query.query.strip())
        )
        if should_log:
            for hit in hits:
                record = hit.record
                updated = await self.repository.update_memory(
                    record.id,
                    {
                        "access_count": int(record.access_count or 0) + 1,
                        "last_accessed_at": reference_now,
                    },
                    owner_id=owner_id,
                )
                if updated is not None:
                    hit.record = updated
                await self.repository.log_access(
                    MemoryAccessEvent(
                        id=_new_id(),
                        memory_id=record.id,
                        access_type="retrieve",
                        query=search_query.query,
                        score=hit.score,
                        context={
                            "reason": hit.reason,
                            "semantic_score": round(hit.semantic_score, 6),
                            "keyword_score": round(hit.keyword_score, 6),
                            "project_id": search_query.project_id,
                        },
                        accessed_at=reference_now,
                        owner_id=owner_id,
                    )
                )
        return hits

    async def retrieve(
        self,
        task_text: str,
        *,
        owner_id: str | None = None,
        project_id: str | None = None,
        limit: int = 5,
        include_global: bool = True,
        record_access: bool = True,
        task_context: Mapping[str, Any] | None = None,
        now: datetime | None = None,
    ) -> tuple[Any, list[MemorySearchHit]]:
        analysis = analyze_task(task_text, project_id=project_id)
        project_ids: list[str | None] | None = None
        resolved_project = project_id or analysis.project_hint
        if resolved_project:
            project_ids = [resolved_project, None] if include_global else [resolved_project]
        else:
            # Without a project context only non-project (personal/global)
            # memories apply; project-scoped memories stay isolated per project.
            project_ids = [None]
        query = MemorySearchQuery(
            query=task_text,
            project_ids=project_ids,
            limit=limit,
            record_access=record_access,
            task_context=dict(task_context or {}),
        )
        hits = await self.search(query, owner_id=owner_id, now=now)
        return analysis, hits

    async def retrieve_context(
        self,
        task_text: str,
        *,
        owner_id: str | None = None,
        project_id: str | None = None,
        limit: int = 5,
        record_access: bool = True,
    ) -> list[dict[str, Any]]:
        _, hits = await self.retrieve(
            task_text,
            owner_id=owner_id,
            project_id=project_id,
            limit=limit,
            record_access=record_access,
        )
        return serialize_context_memories(hits)

    # ------------------------------------------------------------------
    # Consolidation
    # ------------------------------------------------------------------
    async def consolidate(
        self,
        *,
        owner_id: str | None = None,
        apply: bool = True,
        settings: MemorySettings | None = None,
        now: datetime | None = None,
    ) -> ConsolidationReport:
        reference_now = now or datetime.now(UTC)
        resolved_settings = settings or await self.get_settings(owner_id)
        records = await self.repository.list_memories(
            owner_id=owner_id,
            statuses=["active"],
            limit=1000,
        )
        report = ConsolidationReport(applied=apply)

        expired_ids = find_expired_ids(records, now=reference_now)
        if expired_ids:
            report.outdated_ids.extend(expired_ids)
            if apply:
                for memory_id in expired_ids:
                    record = next((item for item in records if item.id == memory_id), None)
                    metadata = dict(record.metadata) if record is not None else {}
                    metadata["outdated_reason"] = "expired"
                    await self.repository.update_memory(
                        memory_id,
                        {"status": "outdated", "metadata": metadata},
                        owner_id=owner_id,
                    )
        active = [record for record in records if record.id not in set(expired_ids)]

        vectors = await self.repository.get_embeddings(
            [record.id for record in active], model=self.embedder.model
        )
        for record in active:
            if record.id not in vectors:
                vectors[record.id] = self.embedder.embed(self._embedding_text(record))

        groups = find_duplicate_groups(
            active,
            threshold=resolved_settings.duplicate_threshold,
            embedder=self.embedder,
            vectors=vectors,
        )
        record_map = {record.id: record for record in active}
        archived_ids: set[str] = set()
        for group in groups:
            members = [record_map[item] for item in group["memory_ids"]]
            report.duplicates_found.append(
                {
                    "primary_id": group["primary_id"],
                    "duplicate_ids": list(group["duplicate_ids"]),
                    "score": group["score"],
                }
            )
            report.merged_ids.extend(group["duplicate_ids"])
            if not apply:
                continue
            merged = merge_duplicate_group(members, primary_id=group["primary_id"])
            await self.repository.update_memory(
                group["primary_id"], merged["updates"], owner_id=owner_id
            )
            for duplicate_id in group["duplicate_ids"]:
                duplicate = record_map[duplicate_id]
                relationship = await self.repository.add_relationship(
                    MemoryRelationshipRecord(
                        id=_new_id(),
                        source_memory_id=group["primary_id"],
                        target_memory_id=duplicate_id,
                        relationship_type="supersedes",
                        confidence=group["score"],
                        rationale="Merged duplicate memory during consolidation",
                        metadata={"action": "merged", "score": group["score"]},
                        status="active",
                        owner_id=owner_id,
                    )
                )
                report.relationships_created.append(relationship.to_dict(iso=True))
                sources = await self.repository.list_sources(duplicate_id)
                if not sources:
                    await self.repository.add_source(
                        MemorySource(
                            id=_new_id(),
                            memory_id=group["primary_id"],
                            source_type=duplicate.source_type,
                            source_id=duplicate.source_id,
                            title="Merged duplicate memory",
                            excerpt=duplicate.content[:400],
                            occurred_at=duplicate.created_at or reference_now,
                            metadata={"merged_from_memory_id": duplicate_id},
                            owner_id=owner_id,
                        )
                    )
                for source in sources:
                    await self.repository.add_source(
                        MemorySource(
                            id=_new_id(),
                            memory_id=group["primary_id"],
                            source_type=source.source_type,
                            source_id=source.source_id,
                            title=source.title,
                            excerpt=source.excerpt,
                            occurred_at=source.occurred_at,
                            metadata={
                                **source.metadata,
                                "merged_from_memory_id": duplicate_id,
                                "merged_source_id": source.id,
                            },
                            owner_id=owner_id,
                        )
                    )
                await self.repository.update_memory(
                    duplicate_id,
                    {
                        "status": "archived",
                        "metadata": {
                            **duplicate.metadata,
                            "merged_into": group["primary_id"],
                            "merged_at": reference_now.isoformat(),
                        },
                    },
                    owner_id=owner_id,
                )
                archived_ids.add(duplicate_id)

        remaining = [record for record in active if record.id not in archived_ids]
        existing_relationships = await self._relationship_index(remaining)
        contradictions = detect_contradictions(
            remaining,
            threshold=resolved_settings.contradiction_threshold,
            importance_threshold=resolved_settings.contradiction_importance_threshold,
            embedder=self.embedder,
            vectors={key: value for key, value in vectors.items() if key in {r.id for r in remaining}},
        )
        for item in contradictions:
            left: MemoryRecord = item["left"]
            right: MemoryRecord = item["right"]
            pair_key = frozenset((left.id, right.id))
            existing_for_pair = [
                rel
                for rel in existing_relationships.get(pair_key, [])
                if rel.relationship_type == "contradicts"
            ]
            if any(rel.status == "resolved" for rel in existing_for_pair):
                continue
            unresolved = next(
                (rel for rel in existing_for_pair if rel.status in ("active", "pending")),
                None,
            )
            if unresolved is not None:
                report.contradictions.append(
                    self._contradiction_entry(unresolved, left, right)
                    | {
                        "requires_user_resolution": bool(
                            unresolved.metadata.get("requires_user_resolution")
                        )
                        or bool(item["requires_user_resolution"])
                    }
                )
                continue
            if not apply:
                report.contradictions.append(
                    {
                        "relationship_id": None,
                        "source_memory_id": left.id,
                        "target_memory_id": right.id,
                        "source_content": left.content,
                        "target_content": right.content,
                        "source_type": left.memory_type,
                        "target_type": right.memory_type,
                        "score": item["score"],
                        "rationale": item["rationale"],
                        "requires_user_resolution": bool(item["requires_user_resolution"]),
                        "status": "detected",
                    }
                )
                continue
            relationship = await self._create_contradiction_relationship(
                left,
                right,
                score=item["score"],
                rationale=item["rationale"],
                requires_user_resolution=bool(item["requires_user_resolution"]),
                owner_id=owner_id,
            )
            report.relationships_created.append(relationship.to_dict(iso=True))
            report.contradictions.append(self._contradiction_entry(relationship, left, right))
        return report

    async def _relationship_index(
        self, records: Sequence[MemoryRecord]
    ) -> dict[frozenset[str], list[MemoryRelationshipRecord]]:
        index: dict[frozenset[str], list[MemoryRelationshipRecord]] = {}
        seen: set[str] = set()
        for record in records:
            for relationship in await self.repository.list_relationships(record.id):
                if relationship.id in seen:
                    continue
                seen.add(relationship.id)
                key = frozenset((relationship.source_memory_id, relationship.target_memory_id))
                index.setdefault(key, []).append(relationship)
        return index

    async def list_unresolved_contradictions(
        self, *, owner_id: str | None = None
    ) -> list[dict[str, Any]]:
        records = await self.repository.list_memories(
            owner_id=owner_id, statuses=None, limit=1000
        )
        record_map = {record.id: record for record in records}
        index = await self._relationship_index(records)
        results: list[dict[str, Any]] = []
        for relationships in index.values():
            for relationship in relationships:
                if relationship.relationship_type != "contradicts":
                    continue
                if relationship.status == "resolved":
                    continue
                requires = bool(relationship.metadata.get("requires_user_resolution"))
                if not requires and relationship.status not in ("active", "pending"):
                    continue
                left = record_map.get(relationship.source_memory_id)
                right = record_map.get(relationship.target_memory_id)
                if left is None or right is None:
                    continue
                results.append(self._contradiction_entry(relationship, left, right))
        results.sort(key=lambda item: item.get("score") or 0, reverse=True)
        return results

    async def resolve_contradiction(
        self,
        relationship_id: str,
        resolution: str,
        *,
        owner_id: str | None = None,
        chosen_memory_id: str | None = None,
    ) -> dict[str, Any] | None:
        relationship = await self.repository.get_relationship(
            relationship_id, owner_id=owner_id
        )
        if relationship is None or relationship.relationship_type != "contradicts":
            return None
        normalized = resolution.strip().lower()
        valid = {
            "keep_source",
            "keep_target",
            "keep_both",
            "mark_outdated",
            "archive_source",
            "archive_target",
        }
        if normalized not in valid:
            raise ValueError(f"Unsupported contradiction resolution: {resolution}")
        source_id = relationship.source_memory_id
        target_id = relationship.target_memory_id
        chosen_id: str | None = None
        outdated_id: str | None = None
        if normalized == "keep_source":
            chosen_id, outdated_id = source_id, target_id
        elif normalized == "keep_target":
            chosen_id, outdated_id = target_id, source_id
        elif normalized == "archive_source":
            chosen_id, outdated_id = target_id, source_id
        elif normalized == "archive_target":
            chosen_id, outdated_id = source_id, target_id
        elif normalized == "mark_outdated":
            if chosen_memory_id not in (source_id, target_id):
                raise ValueError(
                    "mark_outdated requires chosen_memory_id to be one of the contradictory memories"
                )
            chosen_id = chosen_memory_id
            outdated_id = target_id if chosen_id == source_id else source_id
        else:
            chosen_id = None

        if outdated_id:
            existing = await self.repository.get_memory(outdated_id, owner_id=owner_id)
            if existing is not None:
                await self.repository.update_memory(
                    outdated_id,
                    {
                        "status": "outdated",
                        "metadata": {
                            **existing.metadata,
                            "superseded_by": chosen_id,
                            "contradiction_resolution": normalized,
                        },
                    },
                    owner_id=owner_id,
                )
        updated = await self.repository.update_relationship(
            relationship_id,
            {
                "status": "resolved",
                "metadata": {
                    **relationship.metadata,
                    "resolution": normalized,
                    "chosen_memory_id": chosen_id,
                    "resolved_at": datetime.now(UTC).isoformat(),
                },
            },
            owner_id=owner_id,
        )
        return {
            "relationship": updated,
            "chosen_memory_id": chosen_id,
            "outdated_memory_id": outdated_id,
        }

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------
    async def export_memories(
        self, *, owner_id: str | None = None, include_access_logs: bool = False
    ) -> dict[str, Any]:
        records = await self.repository.list_memories(
            owner_id=owner_id, statuses=None, limit=5000
        )
        settings = await self.get_settings(owner_id)
        exported: list[dict[str, Any]] = []
        for record in records:
            data = record.to_dict(iso=True)
            data["sources"] = [
                source.to_dict(iso=True)
                for source in await self.repository.list_sources(record.id)
            ]
            data["relationships"] = [
                relationship.to_dict(iso=True)
                for relationship in await self.repository.list_relationships(record.id)
            ]
            if include_access_logs:
                data["access_logs"] = [
                    event.to_dict(iso=True)
                    for event in await self.repository.list_access_logs(record.id, limit=100)
                ]
            exported.append(data)
        return {
            "version": 1,
            "exported_at": datetime.now(UTC).isoformat(),
            "owner_id": owner_id,
            "count": len(exported),
            "settings": settings.to_dict(),
            "memories": exported,
        }
