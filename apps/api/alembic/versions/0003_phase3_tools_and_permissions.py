"""Phase 3 tool executions and permission policies tables.

Revision ID: 0003_phase3_tools_and_permissions
Revises: 0002_phase2_model_routing
Create Date: 2026-12-16 14:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_phase3_tools_and_permissions"
down_revision: str | Sequence[str] | None = "0002_phase2_model_routing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONType = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    """Create Phase 3 tables: tool_executions and permission_policies."""
    op.create_table(
        "tool_executions",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("task_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("execution_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("project_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("approval_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("invocation_id", sa.String(length=128), nullable=False),
        sa.Column("agent_id", sa.String(length=128), nullable=False),
        sa.Column("tool_id", sa.String(length=128), nullable=False),
        sa.Column("action", sa.String(length=128), nullable=False),
        sa.Column("sanitized_input", JSONType, nullable=False),
        sa.Column("output_summary", JSONType, nullable=True),
        sa.Column("output_reference", sa.Text(), nullable=True),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("permission_level", sa.String(length=32), nullable=False, server_default="read"),
        sa.Column(
            "permission_decision",
            sa.String(length=32),
            nullable=False,
            server_default="allow",
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=64), nullable=False, server_default="completed"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="execution"),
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
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name="fk_tool_executions_owner_id_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["tasks.id"],
            name="fk_tool_executions_task_id_tasks",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["execution_id"],
            ["executions.id"],
            name="fk_tool_executions_execution_id_executions",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name="fk_tool_executions_project_id_projects",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["approval_id"],
            ["approvals.id"],
            name="fk_tool_executions_approval_id_approvals",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_tool_executions"),
        sa.UniqueConstraint("invocation_id", name="uq_tool_executions_invocation_id"),
    )
    op.create_index("ix_tool_executions_owner_id", "tool_executions", ["owner_id"], unique=False)
    op.create_index("ix_tool_executions_task_id", "tool_executions", ["task_id"], unique=False)
    op.create_index(
        "ix_tool_executions_execution_id", "tool_executions", ["execution_id"], unique=False
    )
    op.create_index(
        "ix_tool_executions_project_id", "tool_executions", ["project_id"], unique=False
    )
    op.create_index(
        "ix_tool_executions_approval_id", "tool_executions", ["approval_id"], unique=False
    )
    op.create_index(
        "ix_tool_executions_invocation_id", "tool_executions", ["invocation_id"], unique=True
    )
    op.create_index("ix_tool_executions_agent_id", "tool_executions", ["agent_id"], unique=False)
    op.create_index("ix_tool_executions_tool_id", "tool_executions", ["tool_id"], unique=False)
    op.create_index("ix_tool_executions_status", "tool_executions", ["status"], unique=False)
    op.create_index("ix_tool_executions_created_at", "tool_executions", ["created_at"], unique=False)
    op.create_index(
        "ix_tool_executions_agent_tool", "tool_executions", ["agent_id", "tool_id"], unique=False
    )

    op.create_table(
        "permission_policies",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("actor_pattern", sa.String(length=128), nullable=False),
        sa.Column("tool_id", sa.String(length=128), nullable=False),
        sa.Column("action_pattern", sa.String(length=128), nullable=False, server_default="*"),
        sa.Column("permission_level", sa.String(length=32), nullable=True),
        sa.Column("decision", sa.String(length=32), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("conditions", JSONType, nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=64), nullable=False, server_default="active"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="security"),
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
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name="fk_permission_policies_owner_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_permission_policies"),
    )
    op.create_index(
        "ix_permission_policies_owner_id", "permission_policies", ["owner_id"], unique=False
    )
    op.create_index(
        "ix_permission_policies_actor_pattern",
        "permission_policies",
        ["actor_pattern"],
        unique=False,
    )
    op.create_index(
        "ix_permission_policies_tool_id", "permission_policies", ["tool_id"], unique=False
    )
    op.create_index(
        "ix_permission_policies_status", "permission_policies", ["status"], unique=False
    )
    op.create_index(
        "ix_permission_policies_priority", "permission_policies", ["priority"], unique=False
    )


def downgrade() -> None:
    """Drop Phase 3 tables in reverse order."""
    op.drop_table("permission_policies")
    op.drop_table("tool_executions")
