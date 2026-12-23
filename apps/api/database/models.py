"""Nexus OS — SQLAlchemy 2.x ORM Models (Phase 1 Core Schema)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

JSONType = JSON().with_variant(JSONB(), "postgresql")


def utc_now() -> datetime:
    """Return a timezone-aware UTC datetime."""
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator[datetime]):
    """Timezone-aware UTC DateTime that preserves tzinfo across PostgreSQL and SQLite."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class Base(DeclarativeBase):
    """Declarative base for all Nexus OS ORM models."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class UUIDTimestampMixin:
    """Shared UUID primary key and timezone-aware UTC audit timestamps."""

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
        nullable=False,
    )


class User(UUIDTimestampMixin, Base):
    """System user account (single-user admin model in Phase 1)."""

    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    username: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False, default="Nexus Admin")
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(String(64), nullable=False, default="owner")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_superuser: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    preferences: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="active", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="system")

    sessions: Mapped[list[Session]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    projects: Mapped[list[Project]] = relationship(back_populates="owner")
    conversations: Mapped[list[Conversation]] = relationship(back_populates="owner")


class Session(UUIDTimestampMixin, Base):
    """Authenticated user session persisted for HTTP-only cookie validation."""

    __tablename__ = "sessions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_seen_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utc_now,
        nullable=False,
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONType,
        nullable=False,
        default=dict,
    )
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="active", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="user")

    user: Mapped[User] = relationship(back_populates="sessions")


class Agent(UUIDTimestampMixin, Base):
    """Registered AI agent definition and runtime status."""

    __tablename__ = "agents"

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    slug: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(128), nullable=False, default="specialist")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    default_model_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        default="claude-sonnet-4",
    )
    allowed_tools: Mapped[list[Any]] = mapped_column(JSONType, nullable=False, default=list)
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    config: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="idle", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="system")

    runs: Mapped[list[AgentRun]] = relationship(back_populates="agent")


class Project(UUIDTimestampMixin, Base):
    """Workspace project container for tasks, conversations, and artifacts."""

    __tablename__ = "projects"

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    root_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    repository_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="active", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="workspace")

    owner: Mapped[User | None] = relationship(back_populates="projects")
    tasks: Mapped[list[Task]] = relationship(back_populates="project")
    conversations: Mapped[list[Conversation]] = relationship(back_populates="project")


class Conversation(UUIDTimestampMixin, Base):
    """Dialogue thread between the user and Nexus OS agents/models."""

    __tablename__ = "conversations"

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="New Conversation")
    default_model_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    default_agent_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agents.id", ondelete="SET NULL"),
        nullable=True,
    )
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONType,
        nullable=False,
        default=dict,
    )
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="active", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="personal")

    owner: Mapped[User | None] = relationship(back_populates="conversations")
    project: Mapped[Project | None] = relationship(back_populates="conversations")
    messages: Mapped[list[Message]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="Message.created_at",
    )


class Message(UUIDTimestampMixin, Base):
    """Individual message within a conversation."""

    __tablename__ = "messages"
    __table_args__ = (
        Index("ix_messages_conversation_created", "conversation_id", "created_at"),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    agent_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agents.id", ondelete="SET NULL"),
        nullable=True,
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    model_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    tool_calls: Mapped[list[Any] | dict[str, Any] | None] = mapped_column(
        JSONType,
        nullable=True,
    )
    tool_results: Mapped[list[Any] | dict[str, Any] | None] = mapped_column(
        JSONType,
        nullable=True,
    )
    token_usage: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="completed", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="conversation")

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class Task(UUIDTimestampMixin, Base):
    """Orchestrated unit of work within a project or conversation."""

    __tablename__ = "tasks"
    __table_args__ = (
        Index("ix_tasks_project_status", "project_id", "status"),
    )

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    assigned_agent_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agents.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    parent_task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tasks.id", ondelete="SET NULL"),
        nullable=True,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    input_payload: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    output_payload: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="queued", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="project")

    project: Mapped[Project | None] = relationship(back_populates="tasks")
    executions: Mapped[list[Execution]] = relationship(back_populates="task")


class TaskDependency(UUIDTimestampMixin, Base):
    """Directed dependency edge between tasks in a task graph."""

    __tablename__ = "task_dependencies"
    __table_args__ = (
        UniqueConstraint("task_id", "depends_on_task_id", name="uq_task_dependencies_pair"),
    )

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tasks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    depends_on_task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tasks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    dependency_type: Mapped[str] = mapped_column(String(64), nullable=False, default="blocks")
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="active", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="project")


class Execution(UUIDTimestampMixin, Base):
    """Execution record for a task, workflow, or tool pipeline."""

    __tablename__ = "executions"

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tasks.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    execution_type: Mapped[str] = mapped_column(String(64), nullable=False, default="workflow")
    input_payload: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    output_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    error_detail: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="queued", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="workspace")

    task: Mapped[Task | None] = relationship(back_populates="executions")
    agent_runs: Mapped[list[AgentRun]] = relationship(back_populates="execution")


class AgentRun(UUIDTimestampMixin, Base):
    """Single invocation of an agent against a task or execution."""

    __tablename__ = "agent_runs"
    __table_args__ = (
        Index("ix_agent_runs_agent_created", "agent_id", "created_at"),
    )

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agents.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    execution_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("executions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tasks.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    model_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    input_contract: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    output_contract: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    error_detail: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    tokens_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6),
        nullable=False,
        default=Decimal(0),
    )
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="queued", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="execution")

    agent: Mapped[Agent] = relationship(back_populates="runs")
    execution: Mapped[Execution | None] = relationship(back_populates="agent_runs")


class Artifact(UUIDTimestampMixin, Base):
    """Generated file, report, code bundle, or media artifact."""

    __tablename__ = "artifacts"

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tasks.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    execution_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("executions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    agent_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agent_runs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    artifact_type: Mapped[str] = mapped_column(String(64), nullable=False, default="file")
    mime_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    storage_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSONType,
        nullable=False,
        default=dict,
    )
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="ready", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="project")


class Approval(UUIDTimestampMixin, Base):
    """Human-in-the-loop approval gate for privileged actions."""

    __tablename__ = "approvals"

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tasks.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    agent_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("agent_runs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    resource: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    decision: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="pending", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="security")


class AuditLog(UUIDTimestampMixin, Base):
    """Immutable security and governance audit trail."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_created_at", "created_at"),
    )

    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    trace_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    resource: Mapped[str] = mapped_column(Text, nullable=False)
    decision: Mapped[str] = mapped_column(String(64), nullable=False, default="allow")
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="recorded", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="security")


class ModelRecord(UUIDTimestampMixin, Base):
    """Registered LLM model metadata, capabilities, pricing, and live health state."""

    __tablename__ = "models"

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    model_id: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    model_name: Mapped[str] = mapped_column(String(255), nullable=False)
    litellm_model: Mapped[str] = mapped_column(String(255), nullable=False)
    capabilities: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    context_window: Mapped[int] = mapped_column(Integer, nullable=False, default=128000)
    supports_streaming: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    supports_vision: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    supports_structured_output: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_local: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    metadata_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cost_per_1k_input: Mapped[Decimal] = mapped_column(
        Numeric(12, 6),
        nullable=False,
        default=Decimal(0),
    )
    cost_per_1k_output: Mapped[Decimal] = mapped_column(
        Numeric(12, 6),
        nullable=False,
        default=Decimal(0),
    )
    health_status: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="unknown",
        index=True,
    )
    avg_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rate_limit_remaining: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="system")


class ModelUsageLog(UUIDTimestampMixin, Base):
    """Per-request model invocation, token, cost, latency, and fallback telemetry."""

    __tablename__ = "model_usage_logs"
    __table_args__ = (
        Index("ix_model_usage_logs_created_at", "created_at"),
        Index("ix_model_usage_logs_model_created", "model_id", "created_at"),
    )

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    model_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(64), nullable=False, default="litellm")
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    agent_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    project_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    workflow_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    task_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6),
        nullable=False,
        default=Decimal(0),
    )
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    fallback_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="success", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="telemetry")


class Budget(UUIDTimestampMixin, Base):
    """Spending cap and utilization tracker across request, agent, project, workflow, and global scopes."""

    __tablename__ = "budgets"
    __table_args__ = (
        Index("ix_budgets_scope_lookup", "scope_type", "scope_id", "period"),
    )

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    scope_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    scope_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    limit_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6),
        nullable=False,
        default=Decimal("25.000000"),
    )
    spent_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6),
        nullable=False,
        default=Decimal(0),
    )
    period: Mapped[str] = mapped_column(String(64), nullable=False, default="daily")
    hard_limit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    period_start: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utc_now,
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="active", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="budget")


class ModelBenchmark(UUIDTimestampMixin, Base):
    """Stored benchmark evaluation run results per model and category."""

    __tablename__ = "model_benchmarks"
    __table_args__ = (
        Index("ix_model_benchmarks_model_category", "model_id", "category"),
    )

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    model_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    suite_name: Mapped[str] = mapped_column(String(128), nullable=False, default="default")
    category: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    passed_cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    avg_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6),
        nullable=False,
        default=Decimal(0),
    )
    details: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="completed", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="evaluation")


class ToolExecution(UUIDTimestampMixin, Base):
    """Persisted, redacted execution history record for every tool invocation."""

    __tablename__ = "tool_executions"
    __table_args__ = (
        Index("ix_tool_executions_created_at", "created_at"),
        Index("ix_tool_executions_agent_tool", "agent_id", "tool_id"),
    )

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tasks.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    execution_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("executions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("approvals.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    invocation_id: Mapped[str] = mapped_column(
        String(128), unique=True, index=True, nullable=False
    )
    agent_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    tool_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    sanitized_input: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    output_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    output_reference: Mapped[str | None] = mapped_column(Text, nullable=True)
    exit_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    permission_level: Mapped[str] = mapped_column(String(32), nullable=False, default="read")
    permission_decision: Mapped[str] = mapped_column(String(32), nullable=False, default="allow")
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="completed", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="execution")


class PermissionPolicy(UUIDTimestampMixin, Base):
    """Code-enforced permission policy rule evaluated by PermissionManager."""

    __tablename__ = "permission_policies"
    __table_args__ = (
        Index("ix_permission_policies_priority", "priority"),
    )

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    actor_pattern: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    tool_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    action_pattern: Mapped[str] = mapped_column(String(128), nullable=False, default="*")
    permission_level: Mapped[str | None] = mapped_column(String(32), nullable=True)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    conditions: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="active", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="security")


class OrchestrationRun(UUIDTimestampMixin, Base):
    """Durable record of a Central Intelligence / LangGraph workflow thread."""

    __tablename__ = "orchestration_runs"
    __table_args__ = (
        Index("ix_orchestration_runs_owner_created", "owner_id", "created_at"),
    )

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    thread_id: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    request_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    conversation_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    project_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="chat")
    user_request: Mapped[str] = mapped_column(Text, nullable=False)
    intent: Mapped[str] = mapped_column(String(64), nullable=False, default="CHAT", index=True)
    workflow_type: Mapped[str] = mapped_column(String(64), nullable=False, default="conversational")
    active_node: Mapped[str] = mapped_column(String(64), nullable=False, default="request_intake")
    current_agent: Mapped[str | None] = mapped_column(String(128), nullable=True)
    delegation_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    state_json: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    approval_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    approval_status: Mapped[str] = mapped_column(String(32), nullable=False, default="not_required")
    approval_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    clarification_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    clarification_question: Mapped[str | None] = mapped_column(Text, nullable=True)
    loop_iteration: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_iterations: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    tokens_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, default=Decimal(0))
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    final_response: Mapped[str] = mapped_column(Text, nullable=False, default="")
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="running", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="orchestration")


class OrchestrationCheckpoint(UUIDTimestampMixin, Base):
    """Persistent LangGraph state checkpoint stored per thread and node step."""

    __tablename__ = "orchestration_checkpoints"
    __table_args__ = (
        Index("ix_orchestration_checkpoints_thread_step", "thread_id", "step_number"),
    )

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    thread_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    checkpoint_id: Mapped[str] = mapped_column(
        String(128), unique=True, index=True, nullable=False
    )
    parent_checkpoint_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    node_name: Mapped[str] = mapped_column(String(64), nullable=False)
    step_number: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    state_json: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    interrupt_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    interrupt_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="saved", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="orchestration")


class FactoryRun(UUIDTimestampMixin, Base):
    """Persisted Phase 5 Multi-Agent Software Factory project run."""

    __tablename__ = "factory_runs"
    __table_args__ = (
        Index("ix_factory_runs_owner_created", "owner_id", "created_at"),
    )

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    run_id: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    project_name: Mapped[str] = mapped_column(String(256), nullable=False)
    request_text: Mapped[str] = mapped_column(Text, nullable=False)
    workspace_path: Mapped[str] = mapped_column(Text, nullable=False)
    prd_json: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    architecture_json: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    tasks_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    test_summary_json: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    repair_attempts_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    security_report_json: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    code_review_json: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    delivery_json: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    approval_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    escalation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="running", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="factory")


class DurableWorkflow(UUIDTimestampMixin, Base):
    """Persisted Phase 6 durable workflow execution (Temporal/DB-backed)."""

    __tablename__ = "durable_workflows"
    __table_args__ = (
        Index("ix_durable_workflows_owner_created", "owner_id", "created_at"),
    )

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    execution_id: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    workflow_type: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="long_running")
    current_stage: Mapped[str] = mapped_column(String(128), nullable=False, default="init")
    progress_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    checkpoint_json: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    pending_actions_json: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    completed_actions_json: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    failures_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, nullable=False, default=list)
    stage_attempts_json: Mapped[dict[str, int]] = mapped_column(JSONType, nullable=False, default=dict)
    pause_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    approval_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    backend: Mapped[str] = mapped_column(String(32), nullable=False, default="durable_db")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="pending", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="workflow")


class SavedWorkflow(UUIDTimestampMixin, Base):
    """Saved visual React Flow workflow definition (Step 6.7)."""

    __tablename__ = "saved_workflows"

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    workflow_id: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="long_running")
    definition_json: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    trigger_type: Mapped[str] = mapped_column(String(32), nullable=False, default="one_time")
    trigger_config_json: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="active", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="workflow")


class WorkflowSchedule(UUIDTimestampMixin, Base):
    """Persisted multi-trigger workflow schedule (Step 6.6)."""

    __tablename__ = "workflow_schedules"

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    schedule_id: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    workflow_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    workflow_type: Mapped[str] = mapped_column(String(128), nullable=False, default="scheduled_task")
    trigger_type: Mapped[str] = mapped_column(String(32), nullable=False)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    triggered_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_triggered_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False, default="active", index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="workflow")


__all__ = [
    "Agent",
    "AgentRun",
    "Approval",
    "Artifact",
    "AuditLog",
    "Base",
    "Budget",
    "Conversation",
    "DurableWorkflow",
    "Execution",
    "FactoryRun",
    "JSONType",
    "Message",
    "ModelBenchmark",
    "ModelRecord",
    "ModelUsageLog",
    "OrchestrationCheckpoint",
    "OrchestrationRun",
    "PermissionPolicy",
    "Project",
    "SavedWorkflow",
    "Session",
    "Task",
    "TaskDependency",
    "ToolExecution",
    "UTCDateTime",
    "UUIDTimestampMixin",
    "User",
    "WorkflowSchedule",
    "utc_now",
]
