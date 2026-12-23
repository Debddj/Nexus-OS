"""Phase 6 durable workflows, saved visual workflows, and schedules.

Revision ID: 0006_phase6_durable_workflows
Revises: 0005_phase5_software_factory
Create Date: 2026-12-19 10:25:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_phase6_durable_workflows"
down_revision: str | Sequence[str] | None = "0005_phase5_software_factory"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONType = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    """Create Phase 6 tables."""
    op.create_table(
        "durable_workflows",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("execution_id", sa.String(length=128), nullable=False),
        sa.Column("workflow_type", sa.String(length=128), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False, server_default="long_running"),
        sa.Column("current_stage", sa.String(length=128), nullable=False, server_default="init"),
        sa.Column("progress_pct", sa.Float(), nullable=False, server_default="0"),
        sa.Column("checkpoint_json", JSONType, nullable=False),
        sa.Column("pending_actions_json", JSONType, nullable=False),
        sa.Column("completed_actions_json", JSONType, nullable=False),
        sa.Column("failures_json", JSONType, nullable=False),
        sa.Column("stage_attempts_json", JSONType, nullable=False),
        sa.Column("pause_reason", sa.Text(), nullable=True),
        sa.Column("approval_id", sa.String(length=128), nullable=True),
        sa.Column("backend", sa.String(length=32), nullable=False, server_default="durable_db"),
        sa.Column("metadata_json", JSONType, nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=64), nullable=False, server_default="pending"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="workflow"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("execution_id"),
    )
    op.create_index("ix_durable_workflows_owner_id", "durable_workflows", ["owner_id"])
    op.create_index("ix_durable_workflows_execution_id", "durable_workflows", ["execution_id"])
    op.create_index("ix_durable_workflows_status", "durable_workflows", ["status"])
    op.create_index("ix_durable_workflows_owner_created", "durable_workflows", ["owner_id", "created_at"])

    op.create_table(
        "saved_workflows",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("workflow_id", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("category", sa.String(length=32), nullable=False, server_default="long_running"),
        sa.Column("definition_json", JSONType, nullable=False),
        sa.Column("trigger_type", sa.String(length=32), nullable=False, server_default="one_time"),
        sa.Column("trigger_config_json", JSONType, nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("status", sa.String(length=64), nullable=False, server_default="active"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="workflow"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workflow_id"),
    )
    op.create_index("ix_saved_workflows_owner_id", "saved_workflows", ["owner_id"])
    op.create_index("ix_saved_workflows_workflow_id", "saved_workflows", ["workflow_id"])
    op.create_index("ix_saved_workflows_status", "saved_workflows", ["status"])

    op.create_table(
        "workflow_schedules",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("schedule_id", sa.String(length=128), nullable=False),
        sa.Column("workflow_id", sa.String(length=128), nullable=False),
        sa.Column("workflow_type", sa.String(length=128), nullable=False, server_default="scheduled_task"),
        sa.Column("trigger_type", sa.String(length=32), nullable=False),
        sa.Column("config_json", JSONType, nullable=False),
        sa.Column("triggered_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_triggered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("status", sa.String(length=64), nullable=False, server_default="active"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="workflow"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("schedule_id"),
    )
    op.create_index("ix_workflow_schedules_owner_id", "workflow_schedules", ["owner_id"])
    op.create_index("ix_workflow_schedules_schedule_id", "workflow_schedules", ["schedule_id"])
    op.create_index("ix_workflow_schedules_workflow_id", "workflow_schedules", ["workflow_id"])
    op.create_index("ix_workflow_schedules_status", "workflow_schedules", ["status"])


def downgrade() -> None:
    """Drop Phase 6 tables."""
    op.drop_table("workflow_schedules")
    op.drop_table("saved_workflows")
    op.drop_table("durable_workflows")
