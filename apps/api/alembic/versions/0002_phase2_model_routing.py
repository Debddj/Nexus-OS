"""Phase 2 model routing, telemetry, budgets, and benchmarks tables.

Revision ID: 0002_phase2_model_routing
Revises: 0001_initial_schema
Create Date: 2026-12-16 09:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_phase2_model_routing"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONType = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    """Create Phase 2 tables: models, model_usage_logs, budgets, model_benchmarks."""
    op.create_table(
        "models",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("model_id", sa.String(length=128), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=255), nullable=False),
        sa.Column("litellm_model", sa.String(length=255), nullable=False),
        sa.Column("capabilities", JSONType, nullable=False),
        sa.Column("context_window", sa.Integer(), nullable=False, server_default="128000"),
        sa.Column("supports_streaming", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("supports_vision", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "supports_structured_output",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("is_local", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("metadata_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("cost_per_1k_input", sa.Numeric(precision=12, scale=6), nullable=False, server_default="0"),
        sa.Column("cost_per_1k_output", sa.Numeric(precision=12, scale=6), nullable=False, server_default="0"),
        sa.Column("health_status", sa.String(length=64), nullable=False, server_default="unknown"),
        sa.Column("avg_latency_ms", sa.Float(), nullable=True),
        sa.Column("error_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rate_limit_remaining", sa.Integer(), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=64), nullable=False, server_default="unknown"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="system"),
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
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], name="fk_models_owner_id_users", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_models"),
        sa.UniqueConstraint("model_id", name="uq_models_model_id"),
    )
    op.create_index("ix_models_owner_id", "models", ["owner_id"], unique=False)
    op.create_index("ix_models_model_id", "models", ["model_id"], unique=True)
    op.create_index("ix_models_provider", "models", ["provider"], unique=False)
    op.create_index("ix_models_health_status", "models", ["health_status"], unique=False)
    op.create_index("ix_models_status", "models", ["status"], unique=False)

    op.create_table(
        "model_usage_logs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("model_id", sa.String(length=128), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False, server_default="litellm"),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.Column("agent_id", sa.String(length=128), nullable=True),
        sa.Column("project_id", sa.String(length=128), nullable=True),
        sa.Column("workflow_id", sa.String(length=128), nullable=True),
        sa.Column("task_id", sa.String(length=128), nullable=True),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completion_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Numeric(precision=12, scale=6), nullable=False, server_default="0"),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("fallback_used", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=64), nullable=False, server_default="success"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="telemetry"),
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
            name="fk_model_usage_logs_owner_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_model_usage_logs"),
    )
    op.create_index("ix_model_usage_logs_owner_id", "model_usage_logs", ["owner_id"], unique=False)
    op.create_index("ix_model_usage_logs_model_id", "model_usage_logs", ["model_id"], unique=False)
    op.create_index("ix_model_usage_logs_request_id", "model_usage_logs", ["request_id"], unique=False)
    op.create_index("ix_model_usage_logs_agent_id", "model_usage_logs", ["agent_id"], unique=False)
    op.create_index("ix_model_usage_logs_project_id", "model_usage_logs", ["project_id"], unique=False)
    op.create_index("ix_model_usage_logs_workflow_id", "model_usage_logs", ["workflow_id"], unique=False)
    op.create_index("ix_model_usage_logs_task_id", "model_usage_logs", ["task_id"], unique=False)
    op.create_index("ix_model_usage_logs_status", "model_usage_logs", ["status"], unique=False)
    op.create_index("ix_model_usage_logs_created_at", "model_usage_logs", ["created_at"], unique=False)
    op.create_index(
        "ix_model_usage_logs_model_created",
        "model_usage_logs",
        ["model_id", "created_at"],
        unique=False,
    )

    op.create_table(
        "budgets",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("scope_type", sa.String(length=64), nullable=False),
        sa.Column("scope_id", sa.String(length=128), nullable=True),
        sa.Column(
            "limit_usd",
            sa.Numeric(precision=12, scale=6),
            nullable=False,
            server_default="25.000000",
        ),
        sa.Column("spent_usd", sa.Numeric(precision=12, scale=6), nullable=False, server_default="0"),
        sa.Column("period", sa.String(length=64), nullable=False, server_default="daily"),
        sa.Column("hard_limit", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "period_start",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=64), nullable=False, server_default="active"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="budget"),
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
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], name="fk_budgets_owner_id_users", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_budgets"),
    )
    op.create_index("ix_budgets_owner_id", "budgets", ["owner_id"], unique=False)
    op.create_index("ix_budgets_scope_type", "budgets", ["scope_type"], unique=False)
    op.create_index("ix_budgets_scope_id", "budgets", ["scope_id"], unique=False)
    op.create_index("ix_budgets_status", "budgets", ["status"], unique=False)
    op.create_index("ix_budgets_scope_lookup", "budgets", ["scope_type", "scope_id", "period"], unique=False)

    op.create_table(
        "model_benchmarks",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("model_id", sa.String(length=128), nullable=False),
        sa.Column("suite_name", sa.String(length=128), nullable=False, server_default="default"),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("score", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("passed_cases", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_cases", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("avg_latency_ms", sa.Float(), nullable=True),
        sa.Column("total_cost_usd", sa.Numeric(precision=12, scale=6), nullable=False, server_default="0"),
        sa.Column("details", JSONType, nullable=False),
        sa.Column("status", sa.String(length=64), nullable=False, server_default="completed"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="evaluation"),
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
            name="fk_model_benchmarks_owner_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_model_benchmarks"),
    )
    op.create_index("ix_model_benchmarks_owner_id", "model_benchmarks", ["owner_id"], unique=False)
    op.create_index("ix_model_benchmarks_model_id", "model_benchmarks", ["model_id"], unique=False)
    op.create_index("ix_model_benchmarks_category", "model_benchmarks", ["category"], unique=False)
    op.create_index("ix_model_benchmarks_status", "model_benchmarks", ["status"], unique=False)
    op.create_index(
        "ix_model_benchmarks_model_category",
        "model_benchmarks",
        ["model_id", "category"],
        unique=False,
    )


def downgrade() -> None:
    """Drop Phase 2 tables in reverse order."""
    op.drop_table("model_benchmarks")
    op.drop_table("budgets")
    op.drop_table("model_usage_logs")
    op.drop_table("models")
