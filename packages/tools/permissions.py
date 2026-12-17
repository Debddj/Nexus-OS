"""Nexus OS — Code-enforced Permission Manager and Approval Binding."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from typing import Any, Literal, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from packages.contracts import PermissionOutcome
from packages.tools.redaction import redact_secrets
from packages.tools.schemas import PermissionLevel, ToolDefinition

ALL_TOOL_IDS: tuple[str, ...] = (
    "filesystem",
    "terminal",
    "git",
    "browser",
    "github",
    "docker",
    "database",
    "web_research",
)

LEGACY_CAPABILITY_ALIASES: dict[str, tuple[str, ...]] = {
    "read": ("filesystem:read", "git:read"),
    "write": ("filesystem:workspace_write", "git:workspace_write"),
    "shell": ("terminal", "docker"),
    "test": ("terminal", "browser"),
    "diff": ("git:read",),
    "lint": ("filesystem:read", "terminal"),
    "search": ("web_research:read", "filesystem:read"),
    "fetch": ("web_research:read", "browser:read"),
    # Control-plane capabilities do not grant execution-plane tools.
    "delegate": (),
    "plan": (),
    "approve": (),
    "task_create": (),
    "memory_write": (),
}

_SENSITIVE_ROLES = {"ceo", "orchestrator"}
_WRITE_ROLES = {"coder", "debugger", "terminal-agent", "engineer", "operator"}
_READ_ROLES = {"planner", "researcher", "reviewer"}
_AGENT_ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,62}$")


def _utc_now() -> datetime:
    return datetime.now(UTC)


def normalize_agent_id(raw_id: str, *, fallback: str = "user-member") -> str:
    """Normalize an actor identifier to match ^[a-z][a-z0-9-]{1,62}$."""
    cleaned = re.sub(r"[^a-z0-9-]+", "-", raw_id.lower().strip()).strip("-")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"u-{cleaned}" if cleaned else fallback
    cleaned = cleaned[:63].rstrip("-")
    if not _AGENT_ID_RE.match(cleaned):
        return fallback
    return cleaned


def derive_max_permission_level(
    slug: str,
    role: str = "",
    config: dict[str, Any] | None = None,
) -> PermissionLevel:
    """Derive max_permission_level from agent config, slug, or role."""
    if config and "max_permission_level" in config:
        explicit = config["max_permission_level"]
        if isinstance(explicit, PermissionLevel):
            return explicit
        if isinstance(explicit, str):
            try:
                return PermissionLevel(explicit.lower())
            except ValueError:
                pass

    tokens = {slug.lower().strip(), role.lower().strip()}
    if tokens & _SENSITIVE_ROLES:
        return PermissionLevel.SENSITIVE
    if tokens & _WRITE_ROLES:
        return PermissionLevel.WORKSPACE_WRITE
    if tokens & _READ_ROLES:
        return PermissionLevel.READ
    return PermissionLevel.READ


def compute_arguments_hash(arguments: dict[str, Any]) -> str:
    """Compute canonical SHA-256 hash over raw invocation arguments (excluding approval_id)."""
    filtered = {k: v for k, v in arguments.items() if k != "approval_id"}
    encoded = json.dumps(filtered, sort_keys=True, separators=(",", ":"), default=str).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


class AgentCapabilityProfile(BaseModel):
    """Runtime capability profile for an agent or human principal."""

    model_config = ConfigDict(extra="forbid")

    agent_id: str
    role: str = "specialist"
    is_enabled: bool = True
    max_permission_level: PermissionLevel = PermissionLevel.READ
    allowed_tools: list[str] = Field(default_factory=list)
    denied_tools: list[str] = Field(default_factory=list)
    escalate_via_approval: bool = True


def human_principal_profile(
    *,
    role: str = "owner",
    is_superuser: bool = False,
) -> AgentCapabilityProfile:
    """Build the capability profile for an authenticated human operator or non-owner user."""
    normalized_role = role.lower().strip() if role else "member"
    if is_superuser or normalized_role == "owner":
        return AgentCapabilityProfile(
            agent_id="human-operator",
            role="owner",
            is_enabled=True,
            max_permission_level=PermissionLevel.WORKSPACE_WRITE,
            allowed_tools=list(ALL_TOOL_IDS),
        )
    principal_id = normalize_agent_id(f"user-{normalized_role}", fallback="user-member")
    return AgentCapabilityProfile(
        agent_id=principal_id,
        role=normalized_role,
        is_enabled=True,
        max_permission_level=PermissionLevel.READ,
        allowed_tools=list(ALL_TOOL_IDS),
    )


def profile_from_agent_record(agent: Any) -> AgentCapabilityProfile:
    """Hydrate an AgentCapabilityProfile from an ORM Agent model or mapping."""
    if isinstance(agent, AgentCapabilityProfile):
        return agent
    if isinstance(agent, dict):
        slug = str(agent.get("slug") or agent.get("agent_id") or "")
        role = str(agent.get("role") or "specialist")
        is_enabled = bool(agent.get("is_enabled", True))
        allowed_tools = [str(item) for item in (agent.get("allowed_tools") or [])]
        denied_tools = [str(item) for item in (agent.get("denied_tools") or [])]
        config = dict(agent.get("config") or {})
    else:
        slug = str(getattr(agent, "slug", "") or getattr(agent, "agent_id", ""))
        role = str(getattr(agent, "role", "specialist"))
        is_enabled = bool(getattr(agent, "is_enabled", True))
        allowed_tools = [str(item) for item in (getattr(agent, "allowed_tools", None) or [])]
        denied_tools = [str(item) for item in (getattr(agent, "denied_tools", None) or [])]
        config = dict(getattr(agent, "config", None) or {})

    return AgentCapabilityProfile(
        agent_id=slug,
        role=role,
        is_enabled=is_enabled,
        max_permission_level=derive_max_permission_level(slug, role, config),
        allowed_tools=allowed_tools,
        denied_tools=denied_tools,
    )


def build_default_agent_profiles() -> dict[str, AgentCapabilityProfile]:
    """Return default capability profiles matching apps/api/services/seed.py DEFAULT_AGENTS."""
    defaults = [
        {"slug": "ceo", "role": "orchestrator", "allowed_tools": ["delegate", "plan", "approve"]},
        {"slug": "planner", "role": "planner", "allowed_tools": ["read", "plan", "task_create"]},
        {
            "slug": "coder",
            "role": "engineer",
            "allowed_tools": ["read", "write", "shell", "test"],
        },
        {
            "slug": "researcher",
            "role": "researcher",
            "allowed_tools": ["search", "fetch", "memory_write"],
        },
        {"slug": "debugger", "role": "debugger", "allowed_tools": ["read", "shell", "test"]},
        {"slug": "reviewer", "role": "reviewer", "allowed_tools": ["read", "diff", "lint"]},
        {"slug": "terminal-agent", "role": "operator", "allowed_tools": ["shell"]},
    ]
    return {item["slug"]: profile_from_agent_record(item) for item in defaults}


class PermissionPolicyRule(BaseModel):
    """Explicit policy rule overriding or refining default capability evaluation."""

    model_config = ConfigDict(extra="forbid")

    policy_id: str | None = None
    actor_pattern: str = "*"
    tool_id: str = "*"
    action_pattern: str = "*"
    permission_level: PermissionLevel | None = None
    decision: PermissionOutcome
    priority: int = 100
    conditions: dict[str, Any] = Field(default_factory=dict)
    status: str = "active"


class ApprovalRecord(BaseModel):
    """Single-use, argument-bound approval grant or pending request."""

    model_config = ConfigDict(extra="forbid")

    approval_id: str
    agent_id: str
    tool_id: str
    action: str
    resource: str
    arguments_hash: str
    sanitized_input: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""
    status: Literal["pending", "approved", "rejected", "expired"] = "pending"
    created_at: datetime = Field(default_factory=_utc_now)
    expires_at: datetime | None = None
    decided_at: datetime | None = None
    consumed_at: datetime | None = None


class ApprovalStore(Protocol):
    """Storage interface for creating, inspecting, and consuming single-use approvals."""

    async def get(self, approval_id: str) -> ApprovalRecord | None: ...

    async def create_pending(
        self,
        *,
        agent_id: str,
        tool_id: str,
        action: str,
        resource: str,
        arguments_hash: str,
        sanitized_input: dict[str, Any],
        reason: str,
        expires_at: datetime | None = None,
    ) -> ApprovalRecord: ...

    async def consume(self, approval_id: str) -> ApprovalRecord | None: ...


class InMemoryApprovalStore:
    """In-memory single-use ApprovalStore for unit tests and standalone execution."""

    def __init__(self) -> None:
        self._records: dict[str, ApprovalRecord] = {}

    async def get(self, approval_id: str) -> ApprovalRecord | None:
        return self._records.get(approval_id)

    async def create_pending(
        self,
        *,
        agent_id: str,
        tool_id: str,
        action: str,
        resource: str,
        arguments_hash: str,
        sanitized_input: dict[str, Any],
        reason: str,
        expires_at: datetime | None = None,
    ) -> ApprovalRecord:
        approval_id = str(uuid4())
        record = ApprovalRecord(
            approval_id=approval_id,
            agent_id=agent_id,
            tool_id=tool_id,
            action=action,
            resource=resource,
            arguments_hash=arguments_hash,
            sanitized_input=redact_secrets(sanitized_input),
            reason=reason,
            status="pending",
            expires_at=expires_at,
        )
        self._records[approval_id] = record
        return record

    async def approve(self, approval_id: str) -> ApprovalRecord | None:
        record = self._records.get(approval_id)
        if record is None or record.status != "pending":
            return None
        updated = record.model_copy(update={"status": "approved", "decided_at": _utc_now()})
        self._records[approval_id] = updated
        return updated

    async def reject(self, approval_id: str) -> ApprovalRecord | None:
        record = self._records.get(approval_id)
        if record is None or record.status != "pending":
            return None
        updated = record.model_copy(update={"status": "rejected", "decided_at": _utc_now()})
        self._records[approval_id] = updated
        return updated

    async def consume(self, approval_id: str) -> ApprovalRecord | None:
        record = self._records.get(approval_id)
        if record is None or record.status != "approved" or record.consumed_at is not None:
            return None
        now = _utc_now()
        if record.expires_at is not None and record.expires_at <= now:
            expired = record.model_copy(update={"status": "expired"})
            self._records[approval_id] = expired
            return None
        consumed = record.model_copy(update={"consumed_at": now})
        self._records[approval_id] = consumed
        return consumed


class PermissionEvaluation(BaseModel):
    """Structured result of PermissionManager.evaluate()."""

    model_config = ConfigDict(extra="forbid")

    outcome: PermissionOutcome
    required_level: PermissionLevel
    reason: str
    policy_id: str | None = None
    approval_id: str | None = None
    arguments_hash: str
    resource: str


def _expand_capabilities(entries: Iterable[str]) -> list[str]:
    expanded: list[str] = []
    for raw in entries:
        token = raw.strip()
        if not token:
            continue
        if token in LEGACY_CAPABILITY_ALIASES:
            expanded.extend(LEGACY_CAPABILITY_ALIASES[token])
        else:
            expanded.append(token)
    return expanded


def _is_tool_denied(actor: AgentCapabilityProfile, tool_id: str, action: str) -> bool:
    full_action = f"{tool_id}:{action}"
    for denied in actor.denied_tools:
        if denied in ("*", tool_id, full_action) or fnmatchcase(full_action, denied):
            return True
    return False


def _has_tool_capability(
    actor: AgentCapabilityProfile,
    tool_id: str,
    action: str,
    required_level: PermissionLevel,
) -> tuple[bool, bool]:
    """Return (has_capability, can_escalate_to_sensitive)."""
    if _is_tool_denied(actor, tool_id, action):
        return False, False

    full_action = f"{tool_id}:{action}"

    expanded = _expand_capabilities(actor.allowed_tools)
    has_direct = False
    can_escalate = False

    for cap in expanded:
        if cap == "*" or cap == tool_id or cap == full_action:
            has_direct = True
            can_escalate = True
            continue
        if ":" in cap:
            cap_tool, cap_spec = cap.split(":", 1)
            if cap_tool != tool_id:
                continue
            if cap_spec == action or cap_spec == "*":
                has_direct = True
                can_escalate = True
                continue
            try:
                granted_level = PermissionLevel(cap_spec)
            except ValueError:
                continue
            if required_level <= granted_level:
                has_direct = True
            if (
                required_level == PermissionLevel.SENSITIVE
                and granted_level >= PermissionLevel.WORKSPACE_WRITE
                and actor.escalate_via_approval
            ):
                can_escalate = True

    return has_direct, can_escalate


def _rule_matches(
    rule: PermissionPolicyRule,
    *,
    agent_id: str,
    tool_id: str,
    action: str,
    required_level: PermissionLevel,
    arguments: dict[str, Any],
) -> bool:
    if rule.status != "active":
        return False
    if not fnmatchcase(agent_id, rule.actor_pattern):
        return False
    if not fnmatchcase(tool_id, rule.tool_id):
        return False
    if not fnmatchcase(action, rule.action_pattern):
        return False
    if rule.permission_level is not None and rule.permission_level != required_level:
        return False
    for cond_key, cond_val in rule.conditions.items():
        if arguments.get(cond_key) != cond_val:
            return False
    return True


class PermissionManager:
    """Code-enforced fail-closed authorization and approval gate."""

    def __init__(
        self,
        *,
        approval_store: ApprovalStore | None = None,
        policies: list[PermissionPolicyRule] | None = None,
    ) -> None:
        self.approval_store = approval_store or InMemoryApprovalStore()
        self.policies = list(policies or [])

    async def evaluate(
        self,
        *,
        actor: AgentCapabilityProfile | None,
        tool_def: ToolDefinition,
        action: str,
        arguments: dict[str, Any],
        resource: str = "",
        required_level: PermissionLevel | None = None,
        requires_approval_override: bool = False,
        policies: list[PermissionPolicyRule] | None = None,
        approval_id: str | None = None,
    ) -> PermissionEvaluation:
        tool_id = tool_def.identifier
        effective_level = required_level or tool_def.action_permissions.get(
            action, tool_def.permission_requirements
        )
        effective_resource = resource or f"{tool_id}:{action}"
        arguments_hash = compute_arguments_hash(arguments)

        if actor is None:
            return PermissionEvaluation(
                outcome=PermissionOutcome.DENY,
                required_level=effective_level,
                reason="Unknown actor denied by fail-closed policy.",
                arguments_hash=arguments_hash,
                resource=effective_resource,
            )

        if not actor.is_enabled:
            return PermissionEvaluation(
                outcome=PermissionOutcome.DENY,
                required_level=effective_level,
                reason=f"Actor '{actor.agent_id}' is disabled.",
                arguments_hash=arguments_hash,
                resource=effective_resource,
            )

        active_policies = sorted(
            [*self.policies, *(policies or [])],
            key=lambda rule: rule.priority,
        )
        matching_rules = [
            rule
            for rule in active_policies
            if _rule_matches(
                rule,
                agent_id=actor.agent_id,
                tool_id=tool_id,
                action=action,
                required_level=effective_level,
                arguments=arguments,
            )
        ]

        # Explicit DENY always wins across matching policy rules.
        for rule in matching_rules:
            if rule.decision == PermissionOutcome.DENY:
                return PermissionEvaluation(
                    outcome=PermissionOutcome.DENY,
                    required_level=effective_level,
                    reason=f"Denied by permission policy '{rule.policy_id or 'unnamed'}'.",
                    policy_id=rule.policy_id,
                    arguments_hash=arguments_hash,
                    resource=effective_resource,
                )

        top_rule = matching_rules[0] if matching_rules else None
        policy_allows = top_rule is not None and top_rule.decision == PermissionOutcome.ALLOW
        policy_requires_approval = (
            top_rule is not None and top_rule.decision == PermissionOutcome.REQUIRE_APPROVAL
        )

        if _is_tool_denied(actor, tool_id, action):
            return PermissionEvaluation(
                outcome=PermissionOutcome.DENY,
                required_level=effective_level,
                reason=(
                    f"Tool '{tool_id}:{action}' is explicitly denied for "
                    f"actor '{actor.agent_id}'."
                ),
                arguments_hash=arguments_hash,
                resource=effective_resource,
            )

        has_capability, can_escalate = _has_tool_capability(
            actor, tool_id, action, effective_level
        )
        if not has_capability and not can_escalate:
            if not policy_allows or not actor.escalate_via_approval:
                return PermissionEvaluation(
                    outcome=PermissionOutcome.DENY,
                    required_level=effective_level,
                    reason=(
                        f"Actor '{actor.agent_id}' lacks capability for "
                        f"'{tool_id}:{action}' ({effective_level.value})."
                    ),
                    arguments_hash=arguments_hash,
                    resource=effective_resource,
                )

        # Determine whether human approval is required.
        action_spec = tool_def.actions.get(action)
        tool_policy_approval = (
            (
                tool_def.approval_requirements.requires_approval
                and (
                    not tool_def.approval_requirements.approval_actions
                    or action in tool_def.approval_requirements.approval_actions
                )
            )
            or action in tool_def.approval_requirements.approval_actions
            or (action_spec is not None and action_spec.requires_approval)
        )

        exceeds_max = effective_level > actor.max_permission_level
        if exceeds_max and not actor.escalate_via_approval:
            return PermissionEvaluation(
                outcome=PermissionOutcome.DENY,
                required_level=effective_level,
                reason=(
                    f"Action requires '{effective_level.value}' but actor max level is "
                    f"'{actor.max_permission_level.value}'."
                ),
                arguments_hash=arguments_hash,
                resource=effective_resource,
            )

        hard_approval_required = (
            effective_level == PermissionLevel.SENSITIVE
            or tool_policy_approval
            or requires_approval_override
            or exceeds_max
        )
        soft_approval_required = (
            not policy_allows
            and (
                policy_requires_approval
                or (not has_capability and can_escalate)
            )
        )
        needs_approval = hard_approval_required or soft_approval_required

        if not needs_approval:
            return PermissionEvaluation(
                outcome=PermissionOutcome.ALLOW,
                required_level=effective_level,
                reason=(
                    f"Allowed by policy '{top_rule.policy_id}'."
                    if policy_allows and top_rule is not None
                    else "Authorized by actor capability profile."
                ),
                policy_id=top_rule.policy_id if policy_allows and top_rule is not None else None,
                arguments_hash=arguments_hash,
                resource=effective_resource,
            )

        # Approval gate check.
        if approval_id:
            record = await self.approval_store.get(approval_id)
            if record is None:
                return PermissionEvaluation(
                    outcome=PermissionOutcome.DENY,
                    required_level=effective_level,
                    reason=f"Approval '{approval_id}' was not found.",
                    approval_id=approval_id,
                    arguments_hash=arguments_hash,
                    resource=effective_resource,
                )
            if record.status != "approved":
                return PermissionEvaluation(
                    outcome=PermissionOutcome.DENY,
                    required_level=effective_level,
                    reason=f"Approval '{approval_id}' is '{record.status}', not 'approved'.",
                    approval_id=approval_id,
                    arguments_hash=arguments_hash,
                    resource=effective_resource,
                )
            if record.consumed_at is not None:
                return PermissionEvaluation(
                    outcome=PermissionOutcome.DENY,
                    required_level=effective_level,
                    reason=f"Approval '{approval_id}' has already been consumed.",
                    approval_id=approval_id,
                    arguments_hash=arguments_hash,
                    resource=effective_resource,
                )
            if record.expires_at is not None and record.expires_at <= _utc_now():
                return PermissionEvaluation(
                    outcome=PermissionOutcome.DENY,
                    required_level=effective_level,
                    reason=f"Approval '{approval_id}' has expired.",
                    approval_id=approval_id,
                    arguments_hash=arguments_hash,
                    resource=effective_resource,
                )
            if (
                record.agent_id != actor.agent_id
                or record.tool_id != tool_id
                or record.action != action
                or record.resource != effective_resource
                or record.arguments_hash != arguments_hash
            ):
                return PermissionEvaluation(
                    outcome=PermissionOutcome.DENY,
                    required_level=effective_level,
                    reason=f"Approval '{approval_id}' binding does not match this invocation.",
                    approval_id=approval_id,
                    arguments_hash=arguments_hash,
                    resource=effective_resource,
                )

            consumed = await self.approval_store.consume(approval_id)
            if consumed is None:
                return PermissionEvaluation(
                    outcome=PermissionOutcome.DENY,
                    required_level=effective_level,
                    reason=f"Approval '{approval_id}' could not be consumed.",
                    approval_id=approval_id,
                    arguments_hash=arguments_hash,
                    resource=effective_resource,
                )
            return PermissionEvaluation(
                outcome=PermissionOutcome.ALLOW,
                required_level=effective_level,
                reason=f"Authorized by single-use approval '{approval_id}'.",
                approval_id=approval_id,
                arguments_hash=arguments_hash,
                resource=effective_resource,
            )

        reason = tool_def.approval_requirements.reason_template.format(
            tool_id=tool_id,
            action=action,
            resource=effective_resource,
            level=effective_level.value,
        )
        pending = await self.approval_store.create_pending(
            agent_id=actor.agent_id,
            tool_id=tool_id,
            action=action,
            resource=effective_resource,
            arguments_hash=arguments_hash,
            sanitized_input=redact_secrets(arguments),
            reason=reason,
        )
        return PermissionEvaluation(
            outcome=PermissionOutcome.REQUIRE_APPROVAL,
            required_level=effective_level,
            reason=reason,
            policy_id=top_rule.policy_id if policy_requires_approval and top_rule else None,
            approval_id=pending.approval_id,
            arguments_hash=arguments_hash,
            resource=effective_resource,
        )
