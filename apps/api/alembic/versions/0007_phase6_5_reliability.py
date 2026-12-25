"""Phase 6.5 execution infrastructure and reliability tables.

Revision ID: 0007_phase6_5_reliability
Revises: 0006_phase6_durable_workflows
Create Date: 2026-12-24 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0007_phase6_5_reliability"
down_revision: str | Sequence[str] | None = "0006_phase6_durable_workflows"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONType = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def _base_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    ]


def _owner_fk() -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL")


def upgrade() -> None:
    """Create Phase 6.5 reliability tables."""
    op.create_table(
        "durable_execution_records",
        *_base_columns(),
        sa.Column("execution_id", sa.String(length=128), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=False),
        sa.Column("correlation_id", sa.String(length=128), nullable=True),
        sa.Column("target", sa.String(length=64), nullable=False, server_default="agent"),
        sa.Column("operation", sa.String(length=128), nullable=False),
        sa.Column("agent_id", sa.String(length=128), nullable=False, server_default="system"),
        sa.Column("project_id", sa.String(length=128), nullable=True),
        sa.Column("task_id", sa.String(length=128), nullable=True),
        sa.Column("evaluation_status", sa.String(length=32), nullable=False, server_default="not_evaluated"),
        sa.Column("quality_score", sa.Float(), nullable=True),
        sa.Column("recovery_required", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("cancel_reason", sa.Text(), nullable=True),
        sa.Column("worker_id", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("metadata_json", JSONType, nullable=False),
        sa.Column("status", sa.String(length=64), nullable=False, server_default="pending"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="execution"),
        _owner_fk(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("execution_id"),
    )
    op.create_index("ix_durable_execution_records_owner_id", "durable_execution_records", ["owner_id"])
    op.create_index("ix_durable_execution_records_execution_id", "durable_execution_records", ["execution_id"])
    op.create_index("ix_durable_execution_records_request_id", "durable_execution_records", ["request_id"])
    op.create_index("ix_durable_execution_records_status", "durable_execution_records", ["status"])
    op.create_index("ix_durable_execution_records_owner_created", "durable_execution_records", ["owner_id", "created_at"])
    op.create_index("ix_durable_execution_records_correlation", "durable_execution_records", ["correlation_id"])

    op.create_table(
        "evaluation_outcomes",
        *_base_columns(),
        sa.Column("evaluation_id", sa.String(length=128), nullable=False),
        sa.Column("execution_id", sa.String(length=128), nullable=True),
        sa.Column("correlation_id", sa.String(length=128), nullable=True),
        sa.Column("role", sa.String(length=128), nullable=False),
        sa.Column("input_request", sa.Text(), nullable=False),
        sa.Column("expected_result", sa.Text(), nullable=False),
        sa.Column("actual_result_json", JSONType, nullable=True),
        sa.Column("evaluation", sa.Text(), nullable=False),
        sa.Column("quality_score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("identified_deficiencies_json", JSONType, nullable=False),
        sa.Column("recovery_recommendation", sa.String(length=128), nullable=False, server_default="none"),
        sa.Column("passed", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("status", sa.String(length=64), nullable=False, server_default="passed"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="evaluation"),
        _owner_fk(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("evaluation_id"),
    )
    op.create_index("ix_evaluation_outcomes_owner_id", "evaluation_outcomes", ["owner_id"])
    op.create_index("ix_evaluation_outcomes_evaluation_id", "evaluation_outcomes", ["evaluation_id"])
    op.create_index("ix_evaluation_outcomes_status", "evaluation_outcomes", ["status"])
    op.create_index("ix_evaluation_outcomes_owner_created", "evaluation_outcomes", ["owner_id", "created_at"])
    op.create_index("ix_evaluation_outcomes_execution_id", "evaluation_outcomes", ["execution_id"])
    op.create_index("ix_evaluation_outcomes_correlation_id", "evaluation_outcomes", ["correlation_id"])

    op.create_table(
        "resource_leases",
        *_base_columns(),
        sa.Column("lease_id", sa.String(length=128), nullable=False),
        sa.Column("resource", sa.String(length=32), nullable=False),
        sa.Column("holder", sa.String(length=128), nullable=True),
        sa.Column("provider", sa.String(length=128), nullable=True),
        sa.Column("project_id", sa.String(length=128), nullable=True),
        sa.Column("agent_id", sa.String(length=128), nullable=True),
        sa.Column("acquired_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="resource"),
        _owner_fk(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("lease_id"),
    )
    op.create_index("ix_resource_leases_owner_id", "resource_leases", ["owner_id"])
    op.create_index("ix_resource_leases_lease_id", "resource_leases", ["lease_id"])
    op.create_index("ix_resource_leases_status", "resource_leases", ["status"])
    op.create_index("ix_resource_leases_resource_status", "resource_leases", ["resource", "status"])
    op.create_index("ix_resource_leases_provider_status", "resource_leases", ["provider", "status"])
    op.create_index("ix_resource_leases_project_status", "resource_leases", ["project_id", "status"])
    op.create_index("ix_resource_leases_agent_status", "resource_leases", ["agent_id", "status"])

    op.create_table(
        "provider_rate_limits",
        *_base_columns(),
        sa.Column("provider", sa.String(length=128), nullable=False),
        sa.Column("until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="limited"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="resource"),
        _owner_fk(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider"),
    )
    op.create_index("ix_provider_rate_limits_owner_id", "provider_rate_limits", ["owner_id"])
    op.create_index("ix_provider_rate_limits_provider", "provider_rate_limits", ["provider"])
    op.create_index("ix_provider_rate_limits_status", "provider_rate_limits", ["status"])

    op.create_table(
        "repository_index_snapshots",
        *_base_columns(),
        sa.Column("project_id", sa.String(length=128), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("index_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("root_path", sa.Text(), nullable=False),
        sa.Column("source_commit", sa.String(length=128), nullable=True),
        sa.Column("fingerprint", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("snapshot_json", JSONType, nullable=False),
        sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="indexed"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="knowledge"),
        _owner_fk(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id"),
    )
    op.create_index("ix_repository_index_snapshots_owner_id", "repository_index_snapshots", ["owner_id"])
    op.create_index("ix_repository_index_snapshots_project_id", "repository_index_snapshots", ["project_id"])
    op.create_index("ix_repository_index_snapshots_status", "repository_index_snapshots", ["status"])
    op.create_index("ix_repository_index_snapshots_owner_created", "repository_index_snapshots", ["owner_id", "created_at"])

    op.create_table(
        "repository_index_files",
        *_base_columns(),
        sa.Column("project_id", sa.String(length=128), nullable=False),
        sa.Column("path", sa.String(length=512), nullable=False),
        sa.Column("content_hash", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("language", sa.String(length=64), nullable=False, server_default="unknown"),
        sa.Column("size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("symbols_json", JSONType, nullable=False),
        sa.Column("imports_json", JSONType, nullable=False),
        sa.Column("routes_json", JSONType, nullable=False),
        sa.Column("tables_json", JSONType, nullable=False),
        sa.Column("embedding_json", JSONType, nullable=False),
        sa.Column("is_doc", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_architecture_doc", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="indexed"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="knowledge"),
        _owner_fk(),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_repository_index_files_owner_id", "repository_index_files", ["owner_id"])
    op.create_index("ix_repository_index_files_project_id", "repository_index_files", ["project_id"])
    op.create_index("ix_repository_index_files_status", "repository_index_files", ["status"])
    op.create_index("ix_repository_index_files_project_path", "repository_index_files", ["project_id", "path"])

    for table_name, extra_cols, extra_indexes in (
        (
            "repository_index_symbols",
            [
                sa.Column("project_id", sa.String(length=128), nullable=False),
                sa.Column("file_path", sa.String(length=512), nullable=False),
                sa.Column("symbol_name", sa.String(length=256), nullable=False),
                sa.Column("symbol_kind", sa.String(length=32), nullable=False, server_default="unknown"),
            ],
            [("ix_repository_index_symbols_project_name", ["project_id", "symbol_name"])],
        ),
        (
            "repository_index_dependencies",
            [
                sa.Column("project_id", sa.String(length=128), nullable=False),
                sa.Column("source_path", sa.String(length=512), nullable=False),
                sa.Column("target", sa.String(length=512), nullable=False),
                sa.Column("dependency_type", sa.String(length=32), nullable=False, server_default="import"),
            ],
            [("ix_repository_index_dependencies_project_source", ["project_id", "source_path"])],
        ),
    ):
        op.create_table(
            table_name,
            *_base_columns(),
            *extra_cols,
            sa.Column("status", sa.String(length=32), nullable=False, server_default="indexed"),
            sa.Column("scope", sa.String(length=64), nullable=False, server_default="knowledge"),
            _owner_fk(),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(f"ix_{table_name}_owner_id", table_name, ["owner_id"])
        op.create_index(f"ix_{table_name}_project_id", table_name, ["project_id"])
        op.create_index(f"ix_{table_name}_status", table_name, ["status"])
        for index_name, cols in extra_indexes:
            op.create_index(index_name, table_name, cols)

    op.create_table(
        "agent_messages",
        *_base_columns(),
        sa.Column("message_id", sa.String(length=128), nullable=False),
        sa.Column("correlation_id", sa.String(length=128), nullable=True),
        sa.Column("sender", sa.String(length=128), nullable=False),
        sa.Column("recipient", sa.String(length=128), nullable=False),
        sa.Column("message_type", sa.String(length=64), nullable=False),
        sa.Column("project_id", sa.String(length=128), nullable=True),
        sa.Column("task_id", sa.String(length=128), nullable=True),
        sa.Column("payload_json", JSONType, nullable=False),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="messaging"),
        _owner_fk(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("message_id"),
    )
    op.create_index("ix_agent_messages_owner_id", "agent_messages", ["owner_id"])
    op.create_index("ix_agent_messages_message_id", "agent_messages", ["message_id"])
    op.create_index("ix_agent_messages_recipient", "agent_messages", ["recipient"])
    op.create_index("ix_agent_messages_recipient_status", "agent_messages", ["recipient", "status"])
    op.create_index("ix_agent_messages_project_task", "agent_messages", ["project_id", "task_id"])
    op.create_index("ix_agent_messages_status", "agent_messages", ["status"])
    op.create_index("ix_agent_messages_correlation_id", "agent_messages", ["correlation_id"])
    op.create_index("ix_agent_messages_project_id", "agent_messages", ["project_id"])

    op.create_table(
        "agent_message_receipts",
        *_base_columns(),
        sa.Column("message_id", sa.String(length=128), nullable=False),
        sa.Column("consumer_id", sa.String(length=128), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="processed"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="messaging"),
        _owner_fk(),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_message_receipts_owner_id", "agent_message_receipts", ["owner_id"])
    op.create_index("ix_agent_message_receipts_message_id", "agent_message_receipts", ["message_id"])
    op.create_index("ix_agent_message_receipts_status", "agent_message_receipts", ["status"])
    op.create_index("ix_agent_message_receipts_message_consumer", "agent_message_receipts", ["message_id", "consumer_id"])

    op.create_table(
        "background_jobs",
        *_base_columns(),
        sa.Column("job_id", sa.String(length=128), nullable=False),
        sa.Column("job_type", sa.String(length=128), nullable=False),
        sa.Column("payload_json", JSONType, nullable=False),
        sa.Column("result_json", JSONType, nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_retries", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("claimed_by", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("progress", sa.Float(), nullable=False, server_default="0"),
        sa.Column("progress_message", sa.Text(), nullable=True),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="jobs"),
        _owner_fk(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id"),
    )
    op.create_index("ix_background_jobs_owner_id", "background_jobs", ["owner_id"])
    op.create_index("ix_background_jobs_job_id", "background_jobs", ["job_id"])
    op.create_index("ix_background_jobs_job_type", "background_jobs", ["job_type"])
    op.create_index("ix_background_jobs_status", "background_jobs", ["status"])
    op.create_index("ix_background_jobs_status_created", "background_jobs", ["status", "created_at"])

    op.create_table(
        "background_workers",
        *_base_columns(),
        sa.Column("worker_id", sa.String(length=128), nullable=False),
        sa.Column("queue", sa.String(length=128), nullable=False, server_default="default"),
        sa.Column("current_job_id", sa.String(length=128), nullable=True),
        sa.Column("capabilities_json", JSONType, nullable=False),
        sa.Column("metadata_json", JSONType, nullable=False),
        sa.Column("registered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="online"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="jobs"),
        _owner_fk(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("worker_id"),
    )
    op.create_index("ix_background_workers_owner_id", "background_workers", ["owner_id"])
    op.create_index("ix_background_workers_worker_id", "background_workers", ["worker_id"])
    op.create_index("ix_background_workers_status", "background_workers", ["status"])
    op.create_index("ix_background_workers_queue_status", "background_workers", ["queue", "status"])


def downgrade() -> None:
    """Drop Phase 6.5 reliability tables."""
    for table_name in (
        "background_workers",
        "background_jobs",
        "agent_message_receipts",
        "agent_messages",
        "repository_index_dependencies",
        "repository_index_symbols",
        "repository_index_files",
        "repository_index_snapshots",
        "provider_rate_limits",
        "resource_leases",
        "evaluation_outcomes",
        "durable_execution_records",
    ):
        op.drop_table(table_name)
