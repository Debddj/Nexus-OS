"""Nexus OS — API domain service layer."""

from .audit import record_audit_log
from .budgets import check_budget, ensure_default_budgets, record_usage
from .events import EventBus, event_bus, format_sse
from .health import get_health_payload
from .models import model_service
from .seed import ensure_default_agents
from .terminal_sessions import (
    TerminalOwnershipError,
    TerminalSessionError,
    TerminalSessionManager,
    TerminalSessionNotFoundError,
    terminal_session_manager,
)
from .tools import (
    SQLAlchemyApprovalStore,
    SQLAlchemyExecutionHistoryStore,
    ToolService,
    shared_sandbox_manager,
    tool_service,
)

__all__ = [
    "EventBus",
    "SQLAlchemyApprovalStore",
    "SQLAlchemyExecutionHistoryStore",
    "TerminalOwnershipError",
    "TerminalSessionError",
    "TerminalSessionManager",
    "TerminalSessionNotFoundError",
    "ToolService",
    "check_budget",
    "ensure_default_agents",
    "ensure_default_budgets",
    "event_bus",
    "format_sse",
    "get_health_payload",
    "model_service",
    "record_audit_log",
    "record_usage",
    "shared_sandbox_manager",
    "terminal_session_manager",
    "tool_service",
]
