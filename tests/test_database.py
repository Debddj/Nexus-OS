"""Tests for Nexus OS Phase 1 database manager, ORM models, schema.sql, and Alembic migrations."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from config import settings
from database import (
    Agent,
    AgentMessageReceipt,
    AgentMessageRecord,
    AgentRun,
    Approval,
    Artifact,
    AuditLog,
    BackgroundJobRecord,
    BackgroundWorkerRecord,
    Base,
    Budget,
    Conversation,
    DatabaseManager,
    DurableExecution,
    DurableWorkflow,
    EvaluationOutcome,
    Execution,
    FactoryRun,
    Memory,
    MemoryAccessLog,
    MemoryEmbedding,
    MemoryRelationship,
    MemorySource,
    Message,
    ModelBenchmark,
    ModelRecord,
    ModelUsageLog,
    OrchestrationCheckpoint,
    OrchestrationRun,
    PermissionPolicy,
    Project,
    ProviderRateLimit,
    RepositoryIndexDependency,
    RepositoryIndexFile,
    RepositoryIndexSnapshot,
    RepositoryIndexSymbol,
    ResourceLease,
    SavedWorkflow,
    Session,
    Task,
    TaskDependency,
    ToolExecution,
    User,
    WorkflowSchedule,
    db_manager,
    get_db,
)
from sqlalchemy import Uuid, inspect, select

ROOT_DIR = Path(__file__).resolve().parent.parent
SCHEMA_SQL_PATH = ROOT_DIR / "infrastructure" / "database" / "schema.sql"
ALEMBIC_INI_PATH = ROOT_DIR / "apps" / "api" / "alembic.ini"

PHASE1_TABLES = {
    "users",
    "sessions",
    "conversations",
    "messages",
    "projects",
    "tasks",
    "task_dependencies",
    "executions",
    "agents",
    "agent_runs",
    "artifacts",
    "approvals",
    "audit_logs",
}

PHASE2_TABLES = {
    "models",
    "model_usage_logs",
    "budgets",
    "model_benchmarks",
}

PHASE3_TABLES = {
    "tool_executions",
    "permission_policies",
}

PHASE4_TABLES = {
    "orchestration_runs",
    "orchestration_checkpoints",
}

PHASE5_TABLES = {
    "factory_runs",
}

PHASE6_TABLES = {
    "durable_workflows",
    "saved_workflows",
    "workflow_schedules",
}

PHASE6_5_TABLES = {
    "durable_execution_records",
    "evaluation_outcomes",
    "resource_leases",
    "provider_rate_limits",
    "repository_index_snapshots",
    "repository_index_files",
    "repository_index_symbols",
    "repository_index_dependencies",
    "agent_messages",
    "agent_message_receipts",
    "background_jobs",
    "background_workers",
}

PHASE7_TABLES = {
    "memories",
    "memory_embeddings",
    "memory_sources",
    "memory_relationships",
    "memory_access_logs",
}

EXPECTED_TABLES = (
    PHASE1_TABLES
    | PHASE2_TABLES
    | PHASE3_TABLES
    | PHASE4_TABLES
    | PHASE5_TABLES
    | PHASE6_TABLES
    | PHASE6_5_TABLES
    | PHASE7_TABLES
)

ALL_MODELS = [
    User,
    Session,
    Conversation,
    Message,
    Project,
    Task,
    TaskDependency,
    Execution,
    Agent,
    AgentRun,
    Artifact,
    Approval,
    AuditLog,
    ModelRecord,
    ModelUsageLog,
    Budget,
    ModelBenchmark,
    ToolExecution,
    PermissionPolicy,
    OrchestrationRun,
    OrchestrationCheckpoint,
    FactoryRun,
    DurableWorkflow,
    SavedWorkflow,
    WorkflowSchedule,
    DurableExecution,
    EvaluationOutcome,
    ResourceLease,
    ProviderRateLimit,
    RepositoryIndexSnapshot,
    RepositoryIndexFile,
    RepositoryIndexSymbol,
    RepositoryIndexDependency,
    AgentMessageRecord,
    AgentMessageReceipt,
    BackgroundJobRecord,
    BackgroundWorkerRecord,
    Memory,
    MemoryEmbedding,
    MemorySource,
    MemoryRelationship,
    MemoryAccessLog,
]


def test_settings_auth_and_pool_fields() -> None:
    assert hasattr(settings, "SESSION_COOKIE_NAME")
    assert hasattr(settings, "SESSION_TTL_HOURS")
    assert hasattr(settings, "SESSION_COOKIE_SECURE")
    assert hasattr(settings, "NEXUS_ADMIN_EMAIL")
    assert hasattr(settings, "NEXUS_ADMIN_PASSWORD")
    assert hasattr(settings, "NEXUS_ADMIN_PASSWORD_HASH")
    assert hasattr(settings, "DB_POOL_SIZE")
    assert hasattr(settings, "DB_MAX_OVERFLOW")
    assert settings.DB_POOL_SIZE >= 1
    assert settings.DB_MAX_OVERFLOW >= 0
    assert settings.SESSION_TTL_HOURS >= 1
    assert hasattr(settings, "MODEL_HEALTH_CHECK_INTERVAL_SECONDS")
    assert hasattr(settings, "DEFAULT_GLOBAL_DAILY_BUDGET_USD")
    assert hasattr(settings, "DEFAULT_REQUEST_MAX_COST_USD")
    assert hasattr(settings, "LITELLM_CONFIG_PATH")
    assert settings.MODEL_HEALTH_CHECK_INTERVAL_SECONDS >= 1
    assert settings.DEFAULT_GLOBAL_DAILY_BUDGET_USD > 0
    assert settings.DEFAULT_REQUEST_MAX_COST_USD > 0
    assert settings.LITELLM_CONFIG_PATH.endswith("config.yaml")
    assert hasattr(settings, "NEXUS_WORKSPACES_ROOT")
    assert hasattr(settings, "SANDBOX_DEFAULT_IMAGE")
    assert hasattr(settings, "SANDBOX_DEFAULT_TIMEOUT_SECONDS")
    assert hasattr(settings, "SANDBOX_MEMORY_LIMIT_MB")
    assert hasattr(settings, "SANDBOX_CPU_LIMIT")
    assert hasattr(settings, "SANDBOX_PIDS_LIMIT")
    assert hasattr(settings, "SANDBOX_NETWORK_ENABLED")
    assert hasattr(settings, "SANDBOX_IDLE_TTL_SECONDS")
    assert hasattr(settings, "BROWSER_MAX_DOWNLOAD_BYTES")
    assert settings.SANDBOX_DEFAULT_TIMEOUT_SECONDS >= 1
    assert settings.SANDBOX_MEMORY_LIMIT_MB >= 64
    assert settings.SANDBOX_CPU_LIMIT > 0
    assert settings.SANDBOX_PIDS_LIMIT >= 16
    assert settings.SANDBOX_IDLE_TTL_SECONDS >= 30
    assert settings.BROWSER_MAX_DOWNLOAD_BYTES > 0


def test_all_13_tables_and_required_columns() -> None:
    assert set(Base.metadata.tables.keys()) == EXPECTED_TABLES

    for model in ALL_MODELS:
        table = model.__table__
        pk_cols = list(table.primary_key.columns)
        assert len(pk_cols) == 1, f"{table.name} must have single-column PK"
        pk_col = pk_cols[0]
        assert pk_col.name == "id"
        assert isinstance(pk_col.type, Uuid), f"{table.name}.id must be UUID"

        col_names = set(table.columns.keys())
        for required_col in ("created_at", "updated_at", "status", "scope"):
            assert required_col in col_names, f"{table.name} missing {required_col}"

        if table.name != "users":
            assert ("owner_id" in col_names) or ("user_id" in col_names), (
                f"{table.name} must have owner_id or user_id"
            )


def test_schema_sql_matches_all_13_tables() -> None:
    sql_text = SCHEMA_SQL_PATH.read_text(encoding="utf-8")
    created_tables = set(
        re.findall(r"CREATE TABLE IF NOT EXISTS\s+([a-z_]+)\s*\(", sql_text)
    )
    assert created_tables == EXPECTED_TABLES


def test_pooling_options_for_postgres_and_sqlite() -> None:
    pg_mgr = DatabaseManager(
        database_url="postgresql+asyncpg://nexus:pass@localhost:5432/nexus_os",
        pool_size=12,
        max_overflow=24,
    )
    pg_opts = pg_mgr.engine_options()
    assert pg_mgr.is_sqlite is False
    assert pg_opts["pool_size"] == 12
    assert pg_opts["max_overflow"] == 24
    assert pg_opts["pool_pre_ping"] is True

    sqlite_mgr = DatabaseManager(
        database_url="sqlite+aiosqlite:///:memory:",
        pool_size=12,
        max_overflow=24,
    )
    sqlite_opts = sqlite_mgr.engine_options()
    assert sqlite_mgr.is_sqlite is True
    assert "pool_size" not in sqlite_opts
    assert "max_overflow" not in sqlite_opts
    assert sqlite_opts["pool_pre_ping"] is True
    assert sqlite_opts["connect_args"] == {"check_same_thread": False}


@pytest.mark.asyncio
async def test_database_manager_lifecycle_and_health_check(tmp_path: Path) -> None:
    db_file = tmp_path / "lifecycle.db"
    mgr = DatabaseManager(database_url=f"sqlite+aiosqlite:///{db_file}")

    assert mgr.is_initialized is False
    assert await mgr.health_check() is False

    engine_one = await mgr.startup()
    engine_two = await mgr.startup()
    assert engine_one is engine_two
    assert mgr.is_initialized is True
    assert await mgr.health_check() is True

    await mgr.shutdown()
    assert mgr.is_initialized is False
    assert mgr.engine is None
    assert await mgr.health_check() is False


@pytest.mark.asyncio
async def test_transaction_commit_rollback_and_get_db(tmp_path: Path) -> None:
    db_file = tmp_path / "tx.db"
    mgr = DatabaseManager(database_url=f"sqlite+aiosqlite:///{db_file}")
    await mgr.startup()
    await mgr.create_all_tables()

    try:
        # Auto-commit on normal exit
        async with mgr.session() as session:
            user = User(
                email="commit@nexus.local",
                username="commit_user",
                password_hash="argon2id$placeholder",
            )
            session.add(user)

        async with mgr.session() as session:
            fetched = (
                await session.execute(select(User).where(User.email == "commit@nexus.local"))
            ).scalar_one_or_none()
            assert fetched is not None
            assert isinstance(fetched.id, uuid.UUID)

        # Auto-rollback on exception
        with pytest.raises(RuntimeError, match="boom"):
            async with mgr.session() as session:
                session.add(
                    User(
                        email="rollback@nexus.local",
                        username="rollback_user",
                        password_hash="argon2id$placeholder",
                    )
                )
                raise RuntimeError("boom")

        async with mgr.session() as session:
            rolled_back = (
                await session.execute(select(User).where(User.email == "rollback@nexus.local"))
            ).scalar_one_or_none()
            assert rolled_back is None

        # Dependency generator get_db()
        original_url = db_manager.database_url
        await db_manager.shutdown()
        db_manager.database_url = f"sqlite+aiosqlite:///{db_file}"
        try:
            await db_manager.startup()
            async for dep_session in get_db():
                res = await dep_session.execute(select(User))
                assert len(res.scalars().all()) == 1
                break
        finally:
            await db_manager.shutdown()
            db_manager.database_url = original_url
    finally:
        await mgr.shutdown()


@pytest.mark.asyncio
async def test_crud_all_13_models_with_utc_timestamps_and_uuids(tmp_path: Path) -> None:
    db_file = tmp_path / "models.db"
    mgr = DatabaseManager(database_url=f"sqlite+aiosqlite:///{db_file}")
    await mgr.startup()
    await mgr.create_all_tables()

    try:
        async with mgr.session() as s:
            user = User(
                email="admin@nexus.local",
                username="admin",
                password_hash="hashed",
            )
            s.add(user)
            await s.flush()

            sess = Session(
                user_id=user.id,
                token_hash="sha256_token_abc",
                expires_at=datetime.now(UTC) + timedelta(hours=24),
            )
            agent = Agent(
                owner_id=user.id,
                slug="backend-engineer",
                name="Backend Engineer",
            )
            project = Project(
                owner_id=user.id,
                name="Nexus Core",
                slug="nexus-core",
            )
            s.add_all([sess, agent, project])
            await s.flush()

            convo = Conversation(
                owner_id=user.id,
                project_id=project.id,
                default_agent_id=agent.id,
                title="Phase 1 Kickoff",
            )
            s.add(convo)
            await s.flush()

            msg = Message(
                conversation_id=convo.id,
                user_id=user.id,
                agent_id=agent.id,
                role="user",
                content="Initialize database layer",
            )
            task1 = Task(
                owner_id=user.id,
                project_id=project.id,
                conversation_id=convo.id,
                assigned_agent_id=agent.id,
                title="Schema setup",
            )
            task2 = Task(
                owner_id=user.id,
                project_id=project.id,
                conversation_id=convo.id,
                assigned_agent_id=agent.id,
                title="Run migrations",
            )
            s.add_all([msg, task1, task2])
            await s.flush()

            dep = TaskDependency(
                owner_id=user.id,
                task_id=task2.id,
                depends_on_task_id=task1.id,
            )
            execution = Execution(
                owner_id=user.id,
                task_id=task1.id,
                project_id=project.id,
                execution_type="workflow",
            )
            s.add_all([dep, execution])
            await s.flush()

            agent_run = AgentRun(
                owner_id=user.id,
                agent_id=agent.id,
                execution_id=execution.id,
                task_id=task1.id,
                model_id="claude-sonnet-4",
                tokens_used=250,
                cost_usd=Decimal("0.001500"),
            )
            s.add(agent_run)
            await s.flush()

            artifact = Artifact(
                owner_id=user.id,
                project_id=project.id,
                task_id=task1.id,
                execution_id=execution.id,
                agent_run_id=agent_run.id,
                name="schema.sql",
                artifact_type="code",
            )
            approval = Approval(
                owner_id=user.id,
                task_id=task1.id,
                agent_run_id=agent_run.id,
                action="db:migrate",
                resource="nexus_os",
            )
            audit = AuditLog(
                user_id=user.id,
                trace_id="trace_001",
                actor_id=str(user.id),
                action="auth.login",
                resource="/api/v1/auth/login",
                decision="allow",
            )
            model_record = ModelRecord(
                owner_id=user.id,
                model_id="claude-sonnet-4",
                provider="anthropic",
                model_name="Claude Sonnet 4",
                litellm_model="anthropic/claude-sonnet-4-20250514",
                capabilities=["coding", "reasoning", "tool_calling"],
                supports_streaming=True,
                supports_structured_output=True,
                cost_per_1k_input=Decimal("0.003000"),
                cost_per_1k_output=Decimal("0.015000"),
            )
            usage_log = ModelUsageLog(
                owner_id=user.id,
                model_id="claude-sonnet-4",
                provider="anthropic",
                request_id="req_001",
                agent_id="backend-engineer",
                project_id=str(project.id),
                task_id=str(task1.id),
                prompt_tokens=100,
                completion_tokens=150,
                total_tokens=250,
                cost_usd=Decimal("0.002550"),
                latency_ms=420.5,
            )
            budget = Budget(
                owner_id=user.id,
                scope_type="global",
                scope_id="global",
                limit_usd=Decimal("25.000000"),
                spent_usd=Decimal("0.002550"),
                period="daily",
                hard_limit=True,
            )
            benchmark = ModelBenchmark(
                owner_id=user.id,
                model_id="claude-sonnet-4",
                suite_name="default",
                category="coding",
                score=0.95,
                passed_cases=19,
                total_cases=20,
                avg_latency_ms=380.0,
                total_cost_usd=Decimal("0.012000"),
                details={"notes": "passed"},
            )
            tool_exec = ToolExecution(
                owner_id=user.id,
                task_id=task1.id,
                execution_id=execution.id,
                project_id=project.id,
                approval_id=approval.id,
                invocation_id="inv_001",
                agent_id="coder",
                tool_id="filesystem",
                action="read_file",
                sanitized_input={"path": "README.md"},
                output_summary={"bytes": 128},
                exit_code=0,
                permission_level="read",
                permission_decision="allow",
                duration_ms=14,
            )
            policy = PermissionPolicy(
                owner_id=user.id,
                actor_pattern="coder",
                tool_id="terminal",
                action_pattern="exec",
                permission_level="sensitive",
                decision="require_approval",
                priority=50,
                conditions={"network_enabled": True},
                description="Require approval for networked terminal execution",
            )
            orch_run = OrchestrationRun(
                owner_id=user.id,
                thread_id="thr_db_test_001",
                request_id="req_db_test_001",
                source="chat",
                user_request="Build a test endpoint",
                intent="SOFTWARE_DEVELOPMENT",
                workflow_type="software_factory",
                active_node="final_response",
                state_json={"thread_id": "thr_db_test_001", "status": "completed"},
                status="completed",
            )
            orch_ckpt = OrchestrationCheckpoint(
                owner_id=user.id,
                thread_id="thr_db_test_001",
                checkpoint_id="ckpt_db_test_001",
                node_name="request_intake",
                step_number=1,
                state_json={"thread_id": "thr_db_test_001", "active_node": "request_intake"},
                status="saved",
            )
            factory_run = FactoryRun(
                owner_id=user.id,
                run_id="fac_db_test_001",
                project_name="Sample App",
                request_text="Build a sample app",
                workspace_path="/workspaces/projects/sample-app",
                status="completed",
            )
            durable_wf = DurableWorkflow(
                owner_id=user.id,
                execution_id="dwf_db_test_001",
                workflow_type="software_development",
                category="long_running",
                current_stage="completed",
                progress_pct=100.0,
                status="completed",
            )
            saved_wf = SavedWorkflow(
                owner_id=user.id,
                workflow_id="wf_db_test_001",
                name="Daily Summary",
                status="active",
            )
            wf_sched = WorkflowSchedule(
                owner_id=user.id,
                schedule_id="sch_db_test_001",
                workflow_id="wf_db_test_001",
                trigger_type="repeating",
                status="active",
            )
            now = datetime.now(UTC)
            durable_execution = DurableExecution(
                owner_id=user.id,
                execution_id="exec_db_test_001",
                request_id="req_db_exec_001",
                operation="implement_feature",
                status="completed",
                scope="execution",
                metadata_json={},
            )
            evaluation_outcome = EvaluationOutcome(
                owner_id=user.id,
                evaluation_id="eval_db_test_001",
                execution_id="exec_db_test_001",
                role="backend_engineer",
                input_request="Build a sample app",
                expected_result="Completed implementation",
                evaluation="Output satisfies expected result.",
                quality_score=1.0,
                passed=True,
                status="passed",
                scope="evaluation",
            )
            resource_lease = ResourceLease(
                owner_id=user.id,
                lease_id="lease_db_test_001",
                resource="model",
                holder="worker-db",
                provider="test-provider",
                expires_at=now + timedelta(minutes=5),
                status="active",
                scope="resource",
            )
            provider_rate_limit = ProviderRateLimit(
                owner_id=user.id,
                provider="test-provider",
                until=now + timedelta(minutes=5),
                status="limited",
                scope="resource",
            )
            index_snapshot = RepositoryIndexSnapshot(
                owner_id=user.id,
                project_id="PRJ-DB",
                root_path="/tmp/project",
                fingerprint="fp-db",
                snapshot_json={},
                status="indexed",
                scope="knowledge",
            )
            index_file = RepositoryIndexFile(
                owner_id=user.id,
                project_id="PRJ-DB",
                path="api/auth.py",
                content_hash="hash-db",
                language="python",
                status="indexed",
                scope="knowledge",
            )
            index_symbol = RepositoryIndexSymbol(
                owner_id=user.id,
                project_id="PRJ-DB",
                file_path="api/auth.py",
                symbol_name="login",
                status="indexed",
                scope="knowledge",
            )
            index_dependency = RepositoryIndexDependency(
                owner_id=user.id,
                project_id="PRJ-DB",
                source_path="api/auth.py",
                target="os",
                status="indexed",
                scope="knowledge",
            )
            agent_message = AgentMessageRecord(
                owner_id=user.id,
                message_id="MSG-DB-001",
                sender="architect",
                recipient="backend_engineer",
                message_type="task_assignment",
                payload_json={"objective": "build"},
                status="pending",
                scope="messaging",
            )
            message_receipt = AgentMessageReceipt(
                owner_id=user.id,
                message_id="MSG-DB-001",
                consumer_id="backend_engineer",
                status="processed",
                scope="messaging",
            )
            background_job = BackgroundJobRecord(
                owner_id=user.id,
                job_id="job_db_test_001",
                job_type="software_factory",
                payload_json={},
                status="queued",
                scope="jobs",
            )
            background_worker = BackgroundWorkerRecord(
                owner_id=user.id,
                worker_id="worker_db_test_001",
                queue="default",
                status="online",
                scope="jobs",
            )
            memory = Memory(
                owner_id=user.id,
                content="User prefers tabs over spaces",
                summary="User prefers tabs over spaces",
                memory_type="personal",
                source_type="user",
                source_id="conv_db_test_001",
                project_id="PRJ-DB",
                tags_json=["personal", "preference"],
                structured_data={"kind": "preference"},
                metadata_json={"reason": "explicit"},
                importance=0.8,
                confidence=0.9,
                approval_status="approved",
                access_count=0,
                search_text="user prefers tabs over spaces",
                status="active",
                scope="personal",
            )
            s.add(memory)
            await s.flush()
            memory_embedding = MemoryEmbedding(
                owner_id=user.id,
                memory_id=memory.id,
                model="nexus-hash-v1",
                dimensions=256,
                embedding_json=[0.1] * 256,
                status="active",
                scope="memory",
            )
            memory_source = MemorySource(
                owner_id=user.id,
                memory_id=memory.id,
                source_type="conversation",
                source_id="conv_db_test_001",
                title="Conversation source",
                excerpt="User prefers tabs over spaces",
                occurred_at=now,
                metadata_json={"reason": "explicit"},
                status="active",
                scope="memory",
            )
            memory_relationship = MemoryRelationship(
                owner_id=user.id,
                source_memory_id=memory.id,
                target_memory_id=memory.id,
                relationship_type="related_to",
                confidence=0.8,
                rationale="Self reference fixture",
                metadata_json={},
                status="active",
                scope="memory",
            )
            memory_access_log = MemoryAccessLog(
                owner_id=user.id,
                memory_id=memory.id,
                access_type="retrieve",
                query="tabs",
                score=0.9,
                context_json={"reason": "hybrid"},
                accessed_at=now,
                status="logged",
                scope="memory",
            )
            s.add_all(
                [
                    artifact,
                    approval,
                    audit,
                    model_record,
                    usage_log,
                    budget,
                    benchmark,
                    tool_exec,
                    policy,
                    orch_run,
                    orch_ckpt,
                    factory_run,
                    durable_wf,
                    saved_wf,
                    wf_sched,
                    durable_execution,
                    evaluation_outcome,
                    resource_lease,
                    provider_rate_limit,
                    index_snapshot,
                    index_file,
                    index_symbol,
                    index_dependency,
                    agent_message,
                    message_receipt,
                    background_job,
                    background_worker,
                    memory_embedding,
                    memory_source,
                    memory_relationship,
                    memory_access_log,
                ]
            )

        async with mgr.session() as s:
            for model in ALL_MODELS:
                rows = (await s.execute(select(model))).scalars().all()
                assert len(rows) >= 1, f"Expected persisted row in {model.__tablename__}"
                row = rows[0]
                assert isinstance(row.id, uuid.UUID)
                assert row.created_at.tzinfo == UTC
                assert row.updated_at.tzinfo == UTC
                assert isinstance(row.status, str) and row.status
                assert isinstance(row.scope, str) and row.scope
    finally:
        await mgr.shutdown()


def test_alembic_revision_ids_fit_version_num_column() -> None:
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(Config(str(ALEMBIC_INI_PATH)))
    revisions = list(script.walk_revisions())
    assert revisions
    assert len(script.get_heads()) == 1
    assert all(len(rev.revision) <= 32 for rev in revisions)


def test_alembic_upgrade_and_downgrade_sqlite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "alembic_test.db"
    async_url = f"sqlite+aiosqlite:///{db_file}"
    sync_url = f"sqlite:///{db_file}"

    monkeypatch.setenv("DATABASE_URL", async_url)
    alembic_cfg = Config(str(ALEMBIC_INI_PATH))
    alembic_cfg.set_main_option("sqlalchemy.url", async_url)

    command.upgrade(alembic_cfg, "head")

    from sqlalchemy import create_engine

    sync_engine = create_engine(sync_url)
    try:
        inspector = inspect(sync_engine)
        assert EXPECTED_TABLES.issubset(set(inspector.get_table_names()))
    finally:
        sync_engine.dispose()

    command.downgrade(alembic_cfg, "0007_phase6_5_reliability")

    sync_engine = create_engine(sync_url)
    try:
        inspector = inspect(sync_engine)
        tables_after_p7_downgrade = set(inspector.get_table_names()) - {"alembic_version"}
        assert tables_after_p7_downgrade == (
            PHASE1_TABLES
            | PHASE2_TABLES
            | PHASE3_TABLES
            | PHASE4_TABLES
            | PHASE5_TABLES
            | PHASE6_TABLES
            | PHASE6_5_TABLES
        )
    finally:
        sync_engine.dispose()

    command.downgrade(alembic_cfg, "0006_phase6_durable_workflows")

    sync_engine = create_engine(sync_url)
    try:
        inspector = inspect(sync_engine)
        tables_after_p6_5_downgrade = set(inspector.get_table_names()) - {"alembic_version"}
        assert tables_after_p6_5_downgrade == (
            PHASE1_TABLES | PHASE2_TABLES | PHASE3_TABLES | PHASE4_TABLES | PHASE5_TABLES | PHASE6_TABLES
        )
    finally:
        sync_engine.dispose()

    command.downgrade(alembic_cfg, "0005_phase5_software_factory")

    sync_engine = create_engine(sync_url)
    try:
        inspector = inspect(sync_engine)
        tables_after_p6_downgrade = set(inspector.get_table_names()) - {"alembic_version"}
        assert tables_after_p6_downgrade == (
            PHASE1_TABLES | PHASE2_TABLES | PHASE3_TABLES | PHASE4_TABLES | PHASE5_TABLES
        )
    finally:
        sync_engine.dispose()

    command.downgrade(alembic_cfg, "0004_phase4_orchestration")

    sync_engine = create_engine(sync_url)
    try:
        inspector = inspect(sync_engine)
        tables_after_p5_downgrade = set(inspector.get_table_names()) - {"alembic_version"}
        assert tables_after_p5_downgrade == (
            PHASE1_TABLES | PHASE2_TABLES | PHASE3_TABLES | PHASE4_TABLES
        )
    finally:
        sync_engine.dispose()

    command.downgrade(alembic_cfg, "0003_phase3_tools_permissions")

    sync_engine = create_engine(sync_url)
    try:
        inspector = inspect(sync_engine)
        tables_after_p4_downgrade = set(inspector.get_table_names()) - {"alembic_version"}
        assert tables_after_p4_downgrade == PHASE1_TABLES | PHASE2_TABLES | PHASE3_TABLES
    finally:
        sync_engine.dispose()

    command.downgrade(alembic_cfg, "0002_phase2_model_routing")

    sync_engine = create_engine(sync_url)
    try:
        inspector = inspect(sync_engine)
        tables_after_p3_downgrade = set(inspector.get_table_names()) - {"alembic_version"}
        assert tables_after_p3_downgrade == PHASE1_TABLES | PHASE2_TABLES
    finally:
        sync_engine.dispose()

    command.downgrade(alembic_cfg, "0001_initial_schema")

    sync_engine = create_engine(sync_url)
    try:
        inspector = inspect(sync_engine)
        tables_after_p2_downgrade = set(inspector.get_table_names()) - {"alembic_version"}
        assert tables_after_p2_downgrade == PHASE1_TABLES
    finally:
        sync_engine.dispose()

    command.upgrade(alembic_cfg, "head")

    sync_engine = create_engine(sync_url)
    try:
        inspector = inspect(sync_engine)
        assert EXPECTED_TABLES.issubset(set(inspector.get_table_names()))
    finally:
        sync_engine.dispose()

    command.downgrade(alembic_cfg, "base")

    sync_engine = create_engine(sync_url)
    try:
        inspector = inspect(sync_engine)
        remaining = set(inspector.get_table_names()) - {"alembic_version"}
        assert remaining == set()
    finally:
        sync_engine.dispose()
