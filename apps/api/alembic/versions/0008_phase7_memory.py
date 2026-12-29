"""Phase 7 personalised memory and knowledge management tables.

Revision ID: 0008_phase7_memory
Revises: 0007_phase6_5_reliability
Create Date: 2026-12-28 10:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0008_phase7_memory"
down_revision: str | Sequence[str] | None = "0007_phase6_5_reliability"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSONType = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def _base_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=True),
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
    ]


def _owner_fk() -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL")


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    """Create Phase 7 memory tables and enable pgvector on PostgreSQL."""
    if _is_postgresql():
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "memories",
        *_base_columns(),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("memory_type", sa.String(length=32), nullable=False, server_default="semantic"),
        sa.Column("source_type", sa.String(length=32), nullable=False, server_default="user"),
        sa.Column("source_id", sa.String(length=128), nullable=True),
        sa.Column("project_id", sa.String(length=128), nullable=True),
        sa.Column("tags_json", JSONType, nullable=False),
        sa.Column("structured_data", JSONType, nullable=False),
        sa.Column("metadata_json", JSONType, nullable=False),
        sa.Column("importance", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.8"),
        sa.Column(
            "approval_status",
            sa.String(length=32),
            nullable=False,
            server_default="approved",
        ),
        sa.Column("access_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_accessed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expiration_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("search_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="personal"),
        _owner_fk(),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_memories_owner_id", "memories", ["owner_id"])
    op.create_index("ix_memories_memory_type", "memories", ["memory_type"])
    op.create_index("ix_memories_source_id", "memories", ["source_id"])
    op.create_index("ix_memories_project_id", "memories", ["project_id"])
    op.create_index("ix_memories_expiration_at", "memories", ["expiration_at"])
    op.create_index("ix_memories_status", "memories", ["status"])
    op.create_index("ix_memories_scope", "memories", ["scope"])
    op.create_index("ix_memories_owner_status", "memories", ["owner_id", "status"])
    op.create_index("ix_memories_owner_type", "memories", ["owner_id", "memory_type"])
    op.create_index("ix_memories_project_status", "memories", ["project_id", "status"])

    op.create_table(
        "memory_embeddings",
        *_base_columns(),
        sa.Column("memory_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False, server_default="nexus-hash-v1"),
        sa.Column("dimensions", sa.Integer(), nullable=False, server_default="256"),
        sa.Column("embedding_json", JSONType, nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="memory"),
        sa.ForeignKeyConstraint(["memory_id"], ["memories.id"], ondelete="CASCADE"),
        _owner_fk(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("memory_id", "model", name="uq_memory_embeddings_memory_model"),
    )
    op.create_index("ix_memory_embeddings_owner_id", "memory_embeddings", ["owner_id"])
    op.create_index("ix_memory_embeddings_memory_id", "memory_embeddings", ["memory_id"])
    op.create_index("ix_memory_embeddings_status", "memory_embeddings", ["status"])
    op.create_index(
        "ix_memory_embeddings_memory_model", "memory_embeddings", ["memory_id", "model"]
    )
    if _is_postgresql():
        op.execute(
            "ALTER TABLE memory_embeddings "
            "ADD COLUMN embedding_vector vector(256)"
        )
        op.execute(
            "CREATE INDEX ix_memory_embeddings_vector ON memory_embeddings "
            "USING hnsw (embedding_vector vector_cosine_ops)"
        )

    op.create_table(
        "memory_sources",
        *_base_columns(),
        sa.Column("memory_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False, server_default="user"),
        sa.Column("source_id", sa.String(length=255), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("excerpt", sa.Text(), nullable=False, server_default=""),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("metadata_json", JSONType, nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="memory"),
        sa.ForeignKeyConstraint(["memory_id"], ["memories.id"], ondelete="CASCADE"),
        _owner_fk(),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_memory_sources_owner_id", "memory_sources", ["owner_id"])
    op.create_index("ix_memory_sources_memory_id", "memory_sources", ["memory_id"])
    op.create_index("ix_memory_sources_source_id", "memory_sources", ["source_id"])
    op.create_index("ix_memory_sources_status", "memory_sources", ["status"])
    op.create_index(
        "ix_memory_sources_memory_created", "memory_sources", ["memory_id", "created_at"]
    )

    op.create_table(
        "memory_relationships",
        *_base_columns(),
        sa.Column("source_memory_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("target_memory_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column(
            "relationship_type",
            sa.String(length=32),
            nullable=False,
            server_default="related_to",
        ),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.8"),
        sa.Column("rationale", sa.Text(), nullable=False, server_default=""),
        sa.Column("metadata_json", JSONType, nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="memory"),
        sa.ForeignKeyConstraint(["source_memory_id"], ["memories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_memory_id"], ["memories.id"], ondelete="CASCADE"),
        _owner_fk(),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_memory_relationships_owner_id", "memory_relationships", ["owner_id"])
    op.create_index(
        "ix_memory_relationships_source_memory_id", "memory_relationships", ["source_memory_id"]
    )
    op.create_index(
        "ix_memory_relationships_target_memory_id", "memory_relationships", ["target_memory_id"]
    )
    op.create_index(
        "ix_memory_relationships_relationship_type",
        "memory_relationships",
        ["relationship_type"],
    )
    op.create_index("ix_memory_relationships_status", "memory_relationships", ["status"])
    op.create_index(
        "ix_memory_relationships_source_type",
        "memory_relationships",
        ["source_memory_id", "relationship_type"],
    )
    op.create_index(
        "ix_memory_relationships_target_type",
        "memory_relationships",
        ["target_memory_id", "relationship_type"],
    )

    op.create_table(
        "memory_access_logs",
        *_base_columns(),
        sa.Column("memory_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("access_type", sa.String(length=32), nullable=False, server_default="retrieve"),
        sa.Column("query", sa.Text(), nullable=False, server_default=""),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("context_json", JSONType, nullable=False),
        sa.Column("accessed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="logged"),
        sa.Column("scope", sa.String(length=64), nullable=False, server_default="memory"),
        sa.ForeignKeyConstraint(["memory_id"], ["memories.id"], ondelete="CASCADE"),
        _owner_fk(),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_memory_access_logs_owner_id", "memory_access_logs", ["owner_id"])
    op.create_index("ix_memory_access_logs_memory_id", "memory_access_logs", ["memory_id"])
    op.create_index("ix_memory_access_logs_status", "memory_access_logs", ["status"])
    op.create_index(
        "ix_memory_access_logs_memory_accessed",
        "memory_access_logs",
        ["memory_id", "accessed_at"],
    )


def downgrade() -> None:
    """Drop Phase 7 memory tables."""
    for table_name in (
        "memory_access_logs",
        "memory_relationships",
        "memory_sources",
        "memory_embeddings",
        "memories",
    ):
        op.drop_table(table_name)
