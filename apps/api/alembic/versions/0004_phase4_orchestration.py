"""Phase 4 orchestration runs and persistent checkpoints tables.

Revision ID: 0004_phase4_orchestration
Revises: 0003_phase3_tools_and_permissions
Create Date: 2026-12-19 09:05:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_phase4_orchestration"
down_revision: str | Sequence[str] | None = "0003_phase3_tools_and_permissions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONType = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    """Create Phase 4 tables: orchestration_runs and orchestration_checkpoints."""
    op.create_table(
        "orchestration_runs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("thread_id", sa.String(length=128), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=False),
        sa.Column("conversation_id", sa.String(length=128), nullable=True),
        sa.Column("project_id", sa.String(length=128), nullable=True),
        sa.Column("source", sa.String(length=64), nullable=False, server_default="chat"),
        sa.Column("user_request", sa.Text(), nullable=False),
        sa.Column("intent", sa.String(length=64), nullable=False, server_default="CHAT"),
        sa.Column(
            "workflow_type",
            sa.String(length=64),
            nullable=False,
            server_default="conversational",
        ),
        sa.Column(
            "active_node",
            sa.String(length=64),
            nullable=False,
            server_default="request_intake",
        ),
        sa.Column("current_agent", sa.String(length=128), nullable=True),
        sa.Column("delegation_reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("state_json", JSONType, nullable=False),
        sa.Column("approval_required", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "approval_status",
            sa.String(length=32),
            nullable=False,
            server_default="not_required",
        ),
        sa.Column("approval_id", sa.String(length=128), nullable=True),
        sa.Column(
            "clarification_required",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("clarification_question", sa.Text(), nullable=True),
        sa.Column("loop_iteration", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_iterations", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("tokens_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Numeric(precision=12, scale=6), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("final_response", sa.Text(), nullable=False, server_default=""),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=64), nullable=False, server_default="running"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="orchestration"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("thread_id"),
    )
    op.create_index("ix_orchestration_runs_owner_id", "orchestration_runs", ["owner_id"])
    op.create_index("ix_orchestration_runs_thread_id", "orchestration_runs", ["thread_id"])
    op.create_index("ix_orchestration_runs_request_id", "orchestration_runs", ["request_id"])
    op.create_index(
        "ix_orchestration_runs_conversation_id", "orchestration_runs", ["conversation_id"]
    )
    op.create_index("ix_orchestration_runs_project_id", "orchestration_runs", ["project_id"])
    op.create_index("ix_orchestration_runs_intent", "orchestration_runs", ["intent"])
    op.create_index("ix_orchestration_runs_status", "orchestration_runs", ["status"])
    op.create_index(
        "ix_orchestration_runs_owner_created",
        "orchestration_runs",
        ["owner_id", "created_at"],
    )

    op.create_table(
        "orchestration_checkpoints",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("thread_id", sa.String(length=128), nullable=False),
        sa.Column("checkpoint_id", sa.String(length=128), nullable=False),
        sa.Column("parent_checkpoint_id", sa.String(length=128), nullable=True),
        sa.Column("node_name", sa.String(length=64), nullable=False),
        sa.Column("step_number", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("state_json", JSONType, nullable=False),
        sa.Column("interrupt_type", sa.String(length=64), nullable=True),
        sa.Column("interrupt_payload", JSONType, nullable=True),
        sa.Column("status", sa.String(length=64), nullable=False, server_default="saved"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="orchestration"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("checkpoint_id"),
    )
    op.create_index(
        "ix_orchestration_checkpoints_owner_id", "orchestration_checkpoints", ["owner_id"]
    )
    op.create_index(
        "ix_orchestration_checkpoints_thread_id", "orchestration_checkpoints", ["thread_id"]
    )
    op.create_index(
        "ix_orchestration_checkpoints_checkpoint_id",
        "orchestration_checkpoints",
        ["checkpoint_id"],
    )
    op.create_index(
        "ix_orchestration_checkpoints_status", "orchestration_checkpoints", ["status"]
    )
    op.create_index(
        "ix_orchestration_checkpoints_thread_step",
        "orchestration_checkpoints",
        ["thread_id", "step_number"],
    )


def downgrade() -> None:
    """Drop Phase 4 tables."""
    op.drop_table("orchestration_checkpoints")
    op.drop_table("orchestration_runs")
