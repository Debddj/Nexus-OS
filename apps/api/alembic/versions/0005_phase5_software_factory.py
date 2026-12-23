"""Phase 5 Software Factory runs table.

Revision ID: 0005_phase5_software_factory
Revises: 0004_phase4_orchestration
Create Date: 2026-12-19 10:15:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_phase5_software_factory"
down_revision: str | Sequence[str] | None = "0004_phase4_orchestration"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONType = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    """Create Phase 5 table: factory_runs."""
    op.create_table(
        "factory_runs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("run_id", sa.String(length=128), nullable=False),
        sa.Column("project_name", sa.String(length=256), nullable=False),
        sa.Column("request_text", sa.Text(), nullable=False),
        sa.Column("workspace_path", sa.Text(), nullable=False),
        sa.Column("prd_json", JSONType, nullable=False),
        sa.Column("architecture_json", JSONType, nullable=False),
        sa.Column("tasks_json", JSONType, nullable=False),
        sa.Column("test_summary_json", JSONType, nullable=True),
        sa.Column("repair_attempts_json", JSONType, nullable=False),
        sa.Column("security_report_json", JSONType, nullable=True),
        sa.Column("code_review_json", JSONType, nullable=True),
        sa.Column("delivery_json", JSONType, nullable=True),
        sa.Column("approval_id", sa.String(length=128), nullable=True),
        sa.Column("escalation_reason", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=64), nullable=False, server_default="running"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="factory"),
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
        sa.UniqueConstraint("run_id"),
    )
    op.create_index("ix_factory_runs_owner_id", "factory_runs", ["owner_id"])
    op.create_index("ix_factory_runs_run_id", "factory_runs", ["run_id"])
    op.create_index("ix_factory_runs_status", "factory_runs", ["status"])
    op.create_index("ix_factory_runs_owner_created", "factory_runs", ["owner_id", "created_at"])


def downgrade() -> None:
    """Drop Phase 5 table."""
    op.drop_table("factory_runs")
