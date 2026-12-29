"""Phase 7 package tests: memory models, extraction, retrieval, and consolidation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from packages.memory import (
    MEMORY_TYPES,
    HashingEmbeddingProvider,
    InMemoryMemoryRepository,
    MemoryCandidate,
    MemoryExtractor,
    MemoryManager,
    MemoryRecord,
    MemorySearchQuery,
    MemorySettings,
    MemoryType,
    analyze_task,
    build_procedural_candidate,
    classify_memory,
    cosine_similarity,
    detect_project_memory_kind,
    format_pgvector_literal,
    normalize_memory_type,
    project_knowledge_to_candidates,
    serialize_context_memories,
    tokenize,
)


def test_memory_models_settings_and_embedding_primitives() -> None:
    assert MEMORY_TYPES == ("personal", "episodic", "semantic", "procedural", "project")
    assert normalize_memory_type("preference") == MemoryType.PERSONAL.value
    assert normalize_memory_type("workflow") == "procedural"
    assert normalize_memory_type("task") == "episodic"
    assert normalize_memory_type("unknown", default="semantic") == "semantic"

    record = MemoryRecord(
        id="mem-1",
        content="Prefer dark mode",
        memory_type="preference",
        importance=2.5,
        confidence=-1.0,
    )
    assert record.memory_type == "personal"
    assert record.importance == 1.0
    assert record.confidence == 0.0
    data = record.to_dict(iso=True)
    assert data["type"] == data["memory_type"] == "personal"
    assert data["metadata"] == {}
    assert record.is_active is True

    settings = MemorySettings.from_dict(
        {
            "duplicate_threshold": 0.1,
            "auto_capture_types": ["preference", "project"],
            "unknown_key": "ignored",
        }
    )
    assert settings.duplicate_threshold == 0.5
    assert settings.auto_capture_types == ["personal", "project"]
    assert "unknown_key" not in settings.to_dict()

    embedder = HashingEmbeddingProvider(dimensions=64)
    first = embedder.embed("PostgreSQL pgvector memory search")
    second = embedder.embed("PostgreSQL pgvector memory search")
    other = embedder.embed("Frontend layout with Tailwind CSS")
    assert first == second
    assert len(first) == 64
    assert first != other
    assert cosine_similarity(first, first) == pytest.approx(1.0)
    assert cosine_similarity(first, other) < 0.9
    assert cosine_similarity(first, []) == 0.0

    tokens = tokenize("PostgreSQL APIs are preferred for DB workflows")
    assert "postgre" in tokens
    assert "endpoint" in tokens
    assert "database" in tokens
    literal = format_pgvector_literal(first)
    assert literal.startswith("[") and literal.endswith("]")
    assert len(literal.strip("[]").split(",")) == 64


def test_conversation_extraction_classification_and_verified_procedural_guard() -> None:
    extractor = MemoryExtractor()
    messages = [
        {
            "role": "user",
            "content": "I prefer dark mode. Remember my timezone is UTC+1.",
        },
        {"role": "assistant", "content": "I prefer tabs over spaces."},
        {"role": "user", "content": "How do I configure Docker?"},
        {"role": "user", "content": "First run npm install then run npm test."},
    ]
    candidates = extractor.extract_from_conversation(
        messages, source_id="conv-1", project_id="proj-1"
    )
    contents = [item.content for item in candidates]
    assert contents == ["I prefer dark mode", "my timezone is UTC+1"]
    assert all(item.memory_type == "personal" for item in candidates)
    assert all(item.source_type == "conversation" for item in candidates)
    assert all(item.source_id == "conv-1" for item in candidates)
    explicit = next(item for item in candidates if "timezone" in item.content)
    assert explicit.reason == "explicit"
    assert explicit.metadata["reason"] == "explicit"
    assert explicit.importance >= 0.8
    assert "tabs" not in " ".join(contents)
    assert not any("npm" in item for item in contents)

    assert classify_memory("I prefer tabs over spaces") == "personal"
    assert classify_memory("Yesterday we discussed the roadmap.") == "episodic"
    assert classify_memory("The capital of France is Paris.") == "semantic"
    assert classify_memory("Project architecture uses FastAPI and PostgreSQL") == "project"
    assert classify_memory("Workflow: run pytest before commit") == "procedural"
    assert detect_project_memory_kind("POST /api/v1/memory returns results") == "api_contract"
    assert detect_project_memory_kind("We changed apps/api/main.py") == "important_file"
    assert detect_project_memory_kind("Migration failed with timeout") == "previous_error"
    assert detect_project_memory_kind("Known problem: SQLite locking") == "known_problem"
    assert detect_project_memory_kind("We decided to use pgvector") == "design_decision"

    assert (
        build_procedural_candidate(
            name="Release",
            steps=["run tests", "tag release"],
            tested=False,
            verification_evidence="CI passed",
        )
        is None
    )
    assert (
        build_procedural_candidate(
            name="Release",
            steps=["run tests"],
            tested=True,
            verification_evidence="",
        )
        is None
    )
    procedural = build_procedural_candidate(
        name="Release",
        steps=["run tests", "tag release"],
        tested=True,
        verification_evidence="CI pipeline green",
        project_id="proj-1",
    )
    assert procedural is not None
    assert procedural.memory_type == "procedural"
    assert procedural.structured_data["tested"] is True
    assert procedural.structured_data["steps"] == ["run tests", "tag release"]
    assert "verified" in procedural.tags
    assert "Project memory kind" not in procedural.content
    assert "1. run tests" in procedural.content


def test_task_and_project_knowledge_extraction_facets() -> None:
    extractor = MemoryExtractor()
    failed_task = {
        "title": "Fix login timeout",
        "description": "Login failed under load",
        "status": "failed",
        "error": "upstream timeout after 30s",
    }
    task_candidates = extractor.extract_from_task(
        failed_task, project_id="proj-1", source_id="task-1"
    )
    assert task_candidates
    assert all(item.memory_type == "project" for item in task_candidates)
    assert all(item.scope == "project" for item in task_candidates)
    assert any(
        item.structured_data.get("project_memory_kind") == "previous_error"
        for item in task_candidates
    )
    assert any("Previous error: upstream timeout" in item.content for item in task_candidates)
    assert not any(item.memory_type == "procedural" for item in task_candidates)

    unverified_task = {
        "title": "Deploy pipeline",
        "description": "Deploy the service",
        "status": "completed",
        "steps": ["build", "test", "deploy"],
    }
    unverified_candidates = extractor.extract_from_task(
        unverified_task, project_id="proj-1"
    )
    assert not any(item.memory_type == "procedural" for item in unverified_candidates)

    verified_task = {
        **unverified_task,
        "verified": True,
        "tests_passed": True,
        "verification_evidence": "CI pipeline green",
    }
    verified_candidates = extractor.extract_from_task(verified_task, project_id="proj-1")
    procedural = [item for item in verified_candidates if item.memory_type == "procedural"]
    assert len(procedural) == 1
    assert procedural[0].structured_data["tested"] is True
    assert procedural[0].structured_data["verification_evidence"] == "CI pipeline green"
    assert "build" in procedural[0].content

    knowledge = {
        "architecture": [{"component": "api"}],
        "design_decisions": ["Use PostgreSQL with pgvector"],
        "tech_stack": ["Python", "FastAPI"],
        "important_files": ["apps/api/main.py"],
        "api_contracts": ["POST /api/v1/memory"],
        "known_problems": ["SQLite locking"],
        "previous_errors": ["migration failed"],
        "development_progress": ["Phase 7 implemented"],
    }
    project_candidates = project_knowledge_to_candidates(knowledge, project_id="proj-9")
    kinds = {item.structured_data["project_memory_kind"] for item in project_candidates}
    assert kinds == {
        "architecture",
        "design_decision",
        "tech_stack",
        "important_file",
        "api_contract",
        "known_problem",
        "previous_error",
        "development_progress",
    }
    assert all(item.memory_type == "project" for item in project_candidates)
    assert all(item.scope == "project" for item in project_candidates)
    assert all(item.project_id == "proj-9" for item in project_candidates)
    assert all(item.source_type == "project" for item in project_candidates)


@pytest.mark.asyncio
async def test_manager_creation_approval_policy_and_owner_isolation() -> None:
    repo = InMemoryMemoryRepository()
    manager = MemoryManager(repo)
    owner = "user-a"

    created = await manager.create_memory(
        content="I prefer tabs over spaces",
        memory_type="preference",
        source_type="user",
        source_id="manual-1",
        owner_id=owner,
    )
    assert created.memory_type == "personal"
    assert created.status == "active"
    assert created.approval_status == "approved"
    sources = await manager.get_sources(created.id)
    assert len(sources) == 1
    assert sources[0].source_id == "manual-1"
    assert created.id in repo.embeddings

    with pytest.raises(ValueError):
        await manager.create_memory(content="   ", owner_id=owner)
    with pytest.raises(ValueError):
        await manager.create_memory(
            content="Unverified workflow",
            memory_type="procedural",
            owner_id=owner,
        )
    verified = await manager.create_memory(
        content="Verified workflow: Deploy. Steps: 1. run tests 2. deploy",
        memory_type="procedural",
        structured_data={"tested": True, "verification_evidence": "pytest passed"},
        owner_id=owner,
    )
    assert verified.memory_type == "procedural"
    assert "verified" in verified.tags

    inferred = MemoryCandidate(
        content="I always deploy on Fridays after lunch",
        memory_type="personal",
        importance=0.9,
        confidence=0.9,
        source_type="conversation",
        source_id="conv-1",
    )
    result = await manager.ingest_candidates(
        [inferred], owner_id=owner, run_consolidation=False
    )
    assert len(result["pending"]) == 1
    pending = result["pending"][0]
    assert pending.status == "pending_approval"
    assert pending.approval_status == "pending"
    assert [item.id for item in await manager.list_pending(owner_id=owner)] == [pending.id]
    approved = await manager.approve_memory(pending.id, owner_id=owner)
    assert approved is not None
    assert approved.status == "active"
    assert approved.approval_status == "approved"

    second_inferred = MemoryCandidate(
        content="I usually review pull requests in the morning",
        memory_type="personal",
        importance=0.85,
        confidence=0.9,
        source_type="conversation",
    )
    second_result = await manager.ingest_candidates(
        [second_inferred], owner_id=owner, run_consolidation=False
    )
    rejected = await manager.reject_memory(second_result["pending"][0].id, owner_id=owner)
    assert rejected is not None
    assert rejected.status == "rejected"
    assert rejected.approval_status == "rejected"

    trusted = await manager.ingest_candidates(
        [
            MemoryCandidate(
                content="The team standard is trunk based development",
                memory_type="semantic",
                importance=0.95,
                confidence=0.9,
                source_type="user",
            ),
            MemoryCandidate(
                content="Remember that staging uses port 8443",
                memory_type="semantic",
                importance=0.95,
                confidence=0.9,
                source_type="conversation",
                reason="explicit",
            ),
            build_procedural_candidate(
                name="Run tests",
                steps=["pytest -q"],
                tested=True,
                verification_evidence="All tests green",
            ),
        ],
        owner_id=owner,
        run_consolidation=False,
    )
    assert len(trusted["created"]) == 3
    assert all(item.status == "active" for item in trusted["created"])
    assert trusted["created"][0].approval_status == "approved"
    assert trusted["created"][1].approval_status == "auto"
    assert trusted["created"][2].approval_status == "auto"

    unverified_procedural = MemoryCandidate(
        content="Run the deployment script manually",
        memory_type="procedural",
        importance=0.9,
        confidence=0.9,
        source_type="agent",
    )
    unverified_result = await manager.ingest_candidates(
        [unverified_procedural], owner_id=owner, run_consolidation=False
    )
    assert unverified_result["skipped"][0]["reason"] == "unverified_procedural"

    updated_settings = await manager.update_settings(
        {
            "auto_capture_enabled": False,
            "approval_importance_threshold": 0.75,
            "auto_capture_types": ["personal"],
            "unknown_field": "ignored",
        },
        owner_id=owner,
    )
    assert updated_settings.auto_capture_enabled is False
    assert updated_settings.approval_importance_threshold == 0.75
    assert await manager.get_settings(owner_id=owner) == updated_settings
    assert "unknown_field" not in updated_settings.to_dict()

    disabled = await manager.ingest_candidates(
        [MemoryCandidate(content="Disabled capture candidate", importance=0.8)],
        owner_id=owner,
    )
    assert disabled["skipped"][0]["reason"] == "auto_capture_disabled"
    forced = await manager.ingest_candidates(
        [
            MemoryCandidate(
                content="Semantic capture blocked by type filter",
                memory_type="semantic",
                importance=0.8,
                confidence=0.9,
                source_type="user",
            ),
            MemoryCandidate(
                content="Low confidence memory should be skipped",
                memory_type="personal",
                importance=0.8,
                confidence=0.1,
                source_type="user",
            ),
        ],
        owner_id=owner,
        force=True,
        run_consolidation=False,
    )
    reasons = {item["reason"] for item in forced["skipped"]}
    assert reasons == {"type_disabled", "low_confidence"}

    other = "user-b"
    assert await manager.get_memory(created.id, owner_id=other) is None
    assert await manager.list_memories(owner_id=other) == []
    assert await manager.update_memory(created.id, {"content": "hacked"}, owner_id=other) is None
    assert await manager.delete_memory(created.id, owner_id=other) is False

    global_record = await manager.create_memory(
        content="Global system notice", owner_id=None, source_type="system"
    )
    visible_to_other = await manager.list_memories(owner_id=other)
    assert [item.id for item in visible_to_other] == [global_record.id]


@pytest.mark.asyncio
async def test_hybrid_retrieval_filters_access_logs_dedup_and_expiry() -> None:
    repo = InMemoryMemoryRepository()
    manager = MemoryManager(repo)
    owner = "user-1"

    preference = await manager.create_memory(
        content="I prefer tabs over spaces and Vim keybindings.",
        memory_type="personal",
        tags=["preference"],
        importance=0.9,
        owner_id=owner,
    )
    project_a = await manager.create_memory(
        content="Project architecture uses FastAPI and PostgreSQL for the API.",
        memory_type="project",
        project_id="proj-a",
        scope="project",
        tags=["project", "architecture"],
        owner_id=owner,
    )
    project_b = await manager.create_memory(
        content="Project architecture uses Django and MySQL for legacy billing.",
        memory_type="project",
        project_id="proj-b",
        scope="project",
        tags=["project", "architecture"],
        owner_id=owner,
    )
    global_memory = await manager.create_memory(
        content="Remember to run nightly PostgreSQL backups.",
        memory_type="semantic",
        importance=0.5,
        owner_id=owner,
    )

    hits = await manager.search("tabs Vim", owner_id=owner)
    assert hits
    assert hits[0].record.id == preference.id
    assert hits[0].score > 0
    assert hits[0].keyword_score > 0
    assert "tab" in hits[0].matched_terms
    refreshed = await manager.get_memory(preference.id, owner_id=owner)
    assert refreshed is not None
    assert refreshed.access_count == 1
    assert refreshed.last_accessed_at is not None
    logs = await manager.get_access_logs(preference.id)
    assert len(logs) == 1
    assert logs[0].query == "tabs Vim"

    before_no_access = (await manager.get_memory(project_a.id, owner_id=owner)).access_count
    no_access_hits = await manager.search(
        "FastAPI PostgreSQL API",
        owner_id=owner,
        project_id="proj-a",
        record_access=False,
    )
    assert [hit.record.id for hit in no_access_hits] == [project_a.id]
    assert (
        await manager.get_memory(project_a.id, owner_id=owner)
    ).access_count == before_no_access

    analysis, retrieved = await manager.retrieve(
        "Which API framework and PostgreSQL setup does the project use?",
        owner_id=owner,
        project_id="proj-a",
        record_access=False,
    )
    assert analysis.normalized_query
    assert "which" not in analysis.search_terms
    retrieved_ids = {hit.record.id for hit in retrieved}
    assert project_a.id in retrieved_ids
    assert project_b.id not in retrieved_ids
    assert global_memory.id in retrieved_ids

    context = await manager.retrieve_context(
        "tabs Vim keybindings", owner_id=owner, limit=2, record_access=False
    )
    assert context[0]["id"] == preference.id
    assert context[0]["type"] == "personal"
    assert "score" in context[0] and "match_reason" in context[0]
    serialized = serialize_context_memories(retrieved[:1])
    assert serialized[0]["id"] == retrieved[0].record.id

    filtered = await manager.search(
        MemorySearchQuery(query="", memory_type="project", tags=["architecture"], limit=10),
        owner_id=owner,
    )
    assert {hit.record.id for hit in filtered} == {project_a.id, project_b.id}
    assert all(hit.reason == "recent" and hit.score == 0.0 for hit in filtered)

    scoped = await manager.search(
        "project architecture", owner_id=owner, scope="project", record_access=False
    )
    assert {hit.record.id for hit in scoped} == {project_a.id, project_b.id}

    pending = MemoryCandidate(
        content="I prefer spaces for frontend templates",
        memory_type="personal",
        importance=0.9,
        confidence=0.9,
        source_type="conversation",
    )
    await manager.ingest_candidates([pending], owner_id=owner, run_consolidation=False)
    default_pending_search = await manager.search(
        "frontend templates", owner_id=owner, record_access=False
    )
    assert not any(hit.record.content == pending.content for hit in default_pending_search)
    included_pending_search = await manager.search(
        "frontend templates",
        owner_id=owner,
        include_pending=True,
        record_access=False,
    )
    assert any(hit.record.content == pending.content for hit in included_pending_search)

    duplicate_candidate = MemoryCandidate(
        content="I prefer tabs over spaces and Vim keybindings.",
        memory_type="personal",
        importance=0.95,
        confidence=0.95,
        source_type="conversation",
        source_id="conv-dup",
    )
    count_before = len(await manager.list_memories(owner_id=owner, statuses=None))
    duplicate_result = await manager.ingest_candidates(
        [duplicate_candidate], owner_id=owner, run_consolidation=False
    )
    assert len(duplicate_result["duplicates"]) == 1
    assert duplicate_result["duplicates"][0]["existing_id"] == preference.id
    assert len(await manager.list_memories(owner_id=owner, statuses=None)) == count_before
    reinforced = await manager.get_memory(preference.id, owner_id=owner)
    assert reinforced.metadata["reinforced_count"] == 1
    assert len(await manager.get_sources(preference.id)) >= 2

    expired = await manager.create_memory(
        content="Temporary sprint note about alpha rollout",
        memory_type="semantic",
        tags=["temp"],
        owner_id=owner,
        expiration_at=datetime.now(UTC) - timedelta(hours=1),
    )
    expiry_hits = await manager.search(
        "Temporary sprint note alpha", owner_id=owner, record_access=False
    )
    assert not any(hit.record.id == expired.id for hit in expiry_hits)
    archived = await manager.get_memory(expired.id, owner_id=owner)
    assert archived.status == "outdated"
    assert archived.metadata["outdated_reason"] == "expired"

    empty = await manager.search("", owner_id=owner, limit=2, record_access=False)
    assert len(empty) == 2
    assert all(hit.reason == "recent" for hit in empty)
    assert repo.access_logs
    assert all(log.query == "tabs Vim" for log in repo.access_logs)


@pytest.mark.asyncio
async def test_consolidation_dedup_contradiction_resolution_and_export() -> None:
    repo = InMemoryMemoryRepository()
    manager = MemoryManager(repo)
    owner = "user-3"

    first = await manager.create_memory(
        content="Use pytest fixtures for FastAPI tests",
        memory_type="procedural"
        if False
        else "semantic",
        importance=0.6,
        confidence=0.7,
        tags=["tests"],
        source_type="user",
        source_id="source-1",
        owner_id=owner,
    )
    second = await manager.create_memory(
        content="Use pytest fixtures for FastAPI tests",
        memory_type="semantic",
        importance=0.9,
        confidence=0.8,
        tags=["backend"],
        source_type="user",
        source_id="source-2",
        owner_id=owner,
    )
    preview = await manager.consolidate(owner_id=owner, apply=False)
    assert len(preview.duplicates_found) == 1
    assert preview.duplicates_found[0]["primary_id"] == second.id
    assert preview.merged_ids == [first.id]
    assert (await manager.get_memory(first.id, owner_id=owner)).status == "active"

    report = await manager.consolidate(owner_id=owner, apply=True)
    assert report.merged_ids == [first.id]
    supersedes = [
        rel
        for rel in report.relationships_created
        if rel["relationship_type"] == "supersedes"
    ]
    assert len(supersedes) == 1
    assert supersedes[0]["source_memory_id"] == second.id
    assert supersedes[0]["target_memory_id"] == first.id

    archived = await manager.get_memory(first.id, owner_id=owner)
    assert archived.status == "archived"
    assert archived.metadata["merged_into"] == second.id
    merged = await manager.get_memory(second.id, owner_id=owner)
    assert set(merged.tags) >= {"tests", "backend"}
    assert first.id in merged.metadata["consolidated_from"]
    merged_sources = await manager.get_sources(second.id)
    assert len(merged_sources) >= 2
    assert any(
        source.metadata.get("merged_from_memory_id") == first.id for source in merged_sources
    )
    relationships = await manager.get_relationships(second.id)
    assert any(rel.relationship_type == "supersedes" for rel in relationships)

    preference_a = await manager.create_memory(
        content="I prefer tabs over spaces for indentation in projects",
        memory_type="personal",
        importance=0.8,
        confidence=0.9,
        owner_id=owner,
    )
    preference_b = await manager.create_memory(
        content="I prefer spaces over tabs for indentation in projects",
        memory_type="personal",
        importance=0.8,
        confidence=0.9,
        owner_id=owner,
    )
    contradiction_report = await manager.consolidate(owner_id=owner, apply=True)
    assert contradiction_report.contradictions
    contradiction = next(
        item
        for item in contradiction_report.contradictions
        if {item["source_memory_id"], item["target_memory_id"]}
        == {preference_a.id, preference_b.id}
    )
    assert contradiction["requires_user_resolution"] is True
    assert contradiction["status"] == "pending"
    relationship_id = contradiction["relationship_id"]
    assert relationship_id is not None

    unresolved = await manager.list_unresolved_contradictions(owner_id=owner)
    assert any(item["relationship_id"] == relationship_id for item in unresolved)

    with pytest.raises(ValueError):
        await manager.resolve_contradiction(
            relationship_id, "not-a-resolution", owner_id=owner
        )
    with pytest.raises(ValueError):
        await manager.resolve_contradiction(
            relationship_id,
            "mark_outdated",
            owner_id=owner,
            chosen_memory_id="not-a-member",
        )

    source_id = contradiction["source_memory_id"]
    target_id = contradiction["target_memory_id"]
    assert {source_id, target_id} == {preference_a.id, preference_b.id}
    outcome = await manager.resolve_contradiction(
        relationship_id, "keep_source", owner_id=owner
    )
    assert outcome is not None
    assert outcome["chosen_memory_id"] == source_id
    assert outcome["outdated_memory_id"] == target_id
    assert outcome["relationship"].status == "resolved"
    outdated = await manager.get_memory(target_id, owner_id=owner)
    assert outdated.status == "outdated"
    assert outdated.metadata["superseded_by"] == source_id
    assert not any(
        item["relationship_id"] == relationship_id
        for item in await manager.list_unresolved_contradictions(owner_id=owner)
    )
    rerun = await manager.consolidate(owner_id=owner, apply=True)
    assert not any(
        {item["source_memory_id"], item["target_memory_id"]}
        == {preference_a.id, preference_b.id}
        for item in rerun.contradictions
    )

    exported = await manager.export_memories(owner_id=owner, include_access_logs=True)
    assert exported["version"] == 1
    assert exported["count"] == len(
        await manager.list_memories(owner_id=owner, statuses=None)
    )
    assert "settings" in exported
    exported_by_id = {item["id"]: item for item in exported["memories"]}
    assert "sources" in exported_by_id[second.id]
    assert "relationships" in exported_by_id[second.id]
    assert "access_logs" in exported_by_id[second.id]
    without_logs = await manager.export_memories(
        owner_id=owner, include_access_logs=False
    )
    assert all("access_logs" not in item for item in without_logs["memories"])


@pytest.mark.asyncio
async def test_low_importance_contradiction_and_mark_outdated_resolution() -> None:
    repo = InMemoryMemoryRepository()
    manager = MemoryManager(repo)
    owner = "user-4"

    like = await manager.create_memory(
        content="I like dark mode",
        memory_type="personal",
        importance=0.3,
        confidence=0.8,
        owner_id=owner,
    )
    hate = await manager.create_memory(
        content="I hate dark mode",
        memory_type="personal",
        importance=0.3,
        confidence=0.8,
        owner_id=owner,
    )
    report = await manager.consolidate(owner_id=owner, apply=True)
    assert len(report.contradictions) == 1
    item = report.contradictions[0]
    assert item["requires_user_resolution"] is False
    assert item["status"] == "active"
    assert {item["source_memory_id"], item["target_memory_id"]} == {like.id, hate.id}

    keep_both = await manager.resolve_contradiction(
        item["relationship_id"], "keep_both", owner_id=owner
    )
    assert keep_both is not None
    assert keep_both["chosen_memory_id"] is None
    assert keep_both["outdated_memory_id"] is None
    assert (await manager.get_memory(like.id, owner_id=owner)).status == "active"
    assert (await manager.get_memory(hate.id, owner_id=owner)).status == "active"

    fresh_repo = InMemoryMemoryRepository()
    fresh_manager = MemoryManager(fresh_repo)
    high_a = await fresh_manager.create_memory(
        content="I prefer tabs over spaces for indentation in projects",
        memory_type="personal",
        importance=0.8,
        confidence=0.9,
        owner_id=owner,
    )
    high_b = await fresh_manager.create_memory(
        content="I prefer spaces over tabs for indentation in projects",
        memory_type="personal",
        importance=0.8,
        confidence=0.9,
        owner_id=owner,
    )
    fresh_report = await fresh_manager.consolidate(owner_id=owner, apply=True)
    fresh_item = fresh_report.contradictions[0]
    assert fresh_item["requires_user_resolution"] is True
    marked = await fresh_manager.resolve_contradiction(
        fresh_item["relationship_id"],
        "mark_outdated",
        owner_id=owner,
        chosen_memory_id=high_b.id,
    )
    assert marked is not None
    assert marked["chosen_memory_id"] == high_b.id
    assert marked["outdated_memory_id"] == high_a.id
    assert (await fresh_manager.get_memory(high_a.id, owner_id=owner)).status == "outdated"
    assert (await fresh_manager.get_memory(high_b.id, owner_id=owner)).status == "active"

    unrelated_a = await fresh_manager.create_memory(
        content="The API listens on port 8080", owner_id=owner
    )
    unrelated_b = await fresh_manager.create_memory(
        content="The frontend uses Tailwind CSS", owner_id=owner
    )
    assert unrelated_a.id != unrelated_b.id


def test_task_analysis_and_ranking_helpers() -> None:
    analysis = analyze_task(
        "project demo-app api preference preferences yesterday",
        project_id=None,
    )
    assert analysis.project_hint == "demo-app"
    assert analysis.likely_type == "personal"
    assert analysis.search_terms

    uuid_analysis = analyze_task(
        "Fix bug in 123e4567-e89b-12d3-a456-426614174000 then explain how to deploy"
    )
    assert uuid_analysis.project_hint == "123e4567-e89b-12d3-a456-426614174000"
    assert uuid_analysis.likely_type == "procedural"
    assert analyze_task("   ").is_empty is True
