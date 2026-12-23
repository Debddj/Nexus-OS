"""Nexus OS — Runtime Policy Engine (Improvement 1)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from packages.execution_runtime.execution_request import ExecutionRequest

_RANK = {"read": 1, "workspace_write": 2, "sensitive": 3}


class PolicyDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: str  # allow | deny | require_approval
    reason: str


class PolicyEngine:
    """Enforces permission ceilings and approval requirements in code before execution."""

    def evaluate(self, request: ExecutionRequest) -> PolicyDecision:
        req_rank = _RANK.get(request.required_permission, 99)
        ctx_rank = _RANK.get(request.context.permission_level, 0)

        if request.required_permission == "sensitive" and not request.approval_granted:
            return PolicyDecision(
                decision="require_approval",
                reason=f"Operation '{request.operation}' requires explicit human approval.",
            )
        if req_rank > ctx_rank:
            return PolicyDecision(
                decision="deny",
                reason=(
                    f"Required permission '{request.required_permission}' exceeds "
                    f"context ceiling '{request.context.permission_level}'."
                ),
            )
        return PolicyDecision(decision="allow", reason="Policy checks passed.")
