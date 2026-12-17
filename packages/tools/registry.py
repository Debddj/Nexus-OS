"""Nexus OS — ToolRegistry, ToolExecutor, and default tool wiring."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from packages.contracts import PermissionOutcome
from packages.tools.adapters import (
    DatabaseAdapter,
    DatabaseTool,
    GitHubAdapter,
    GitHubTool,
    WebResearchAdapter,
    WebResearchTool,
)
from packages.tools.browser import (
    DEFAULT_MAX_DOWNLOAD_BYTES,
    BrowserBackend,
    BrowserTool,
)
from packages.tools.docker_tool import DockerTool
from packages.tools.exceptions import (
    ToolApprovalRequiredError,
    ToolError,
    ToolExecutionError,
    ToolNotFoundError,
    ToolPermissionDeniedError,
    ToolTimeoutError,
    ToolValidationError,
)
from packages.tools.filesystem import FilesystemTool
from packages.tools.git_tool import GitRunner, GitTool, LocalSafeGitRunner, SandboxGitRunner
from packages.tools.history import (
    ExecutionHistoryStore,
    InMemoryExecutionHistoryStore,
    ToolExecutionRecord,
)
from packages.tools.permissions import (
    AgentCapabilityProfile,
    PermissionManager,
    PermissionPolicyRule,
)
from packages.tools.redaction import redact_secrets
from packages.tools.schemas import (
    BaseTool,
    ToolDefinition,
    ToolExecutionContext,
    ToolHandler,
    ToolResult,
    ToolSpec,
)
from packages.tools.terminal import SandboxManagerProtocol, TerminalTool

__all__ = [
    "BaseTool",
    "ToolExecutor",
    "ToolHandler",
    "ToolRegistry",
    "create_default_registry",
]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class ToolRegistry:
    """Central registry holding all available Nexus OS tools and definitions."""

    def __init__(self) -> None:
        self._tools: dict[str, BaseTool] = {}
        self._specs: dict[str, ToolSpec] = {}

    def register(self, tool: BaseTool) -> None:
        self._tools[tool.definition.identifier] = tool

    def register_spec(self, spec: ToolSpec) -> None:
        self._specs[spec.name] = spec

    def has(self, tool_id: str) -> bool:
        return tool_id in self._tools

    def get(self, tool_id: str) -> BaseTool:
        tool = self._tools.get(tool_id)
        if tool is None:
            raise ToolNotFoundError(tool_id)
        return tool

    def get_definition(self, tool_id: str) -> ToolDefinition:
        return self.get(tool_id).definition

    def list_tools(self) -> list[BaseTool]:
        return list(self._tools.values())

    def list_definitions(self) -> list[ToolDefinition]:
        return [tool.definition for tool in self._tools.values()]


class ToolExecutor:
    """Control-plane coordinator enforcing permissions and recording execution history."""

    def __init__(
        self,
        registry: ToolRegistry,
        permission_manager: PermissionManager | None = None,
        history_store: ExecutionHistoryStore | None = None,
    ) -> None:
        self.registry = registry
        self.permission_manager = permission_manager or PermissionManager()
        self.history_store = history_store or InMemoryExecutionHistoryStore()

    async def invoke(
        self,
        *,
        tool_id: str,
        action: str,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
        actor: AgentCapabilityProfile | None = None,
        policies: list[PermissionPolicyRule] | None = None,
    ) -> ToolResult:
        tool = self.registry.get(tool_id)
        tool_def = tool.definition
        sanitized_input = redact_secrets(arguments)
        started_at = _utc_now()
        started_perf = time.perf_counter()

        required_level = tool.resolve_required_level(action, arguments)
        resource = tool.resolve_resource(action, arguments)
        requires_approval_override = tool.requires_approval(action, arguments)

        evaluation = await self.permission_manager.evaluate(
            actor=actor,
            tool_def=tool_def,
            action=action,
            arguments=arguments,
            resource=resource,
            required_level=required_level,
            requires_approval_override=requires_approval_override,
            policies=policies,
            approval_id=context.approval_id,
        )

        if evaluation.outcome == PermissionOutcome.DENY:
            ended_at = _utc_now()
            await self.history_store.record_start(
                ToolExecutionRecord(
                    invocation_id=context.invocation_id,
                    calling_agent=context.agent_id,
                    tool_id=tool_id,
                    action=action,
                    sanitized_input=sanitized_input,
                    started_at=started_at,
                    ended_at=ended_at,
                    duration_ms=0,
                    exit_code=1,
                    error=redact_secrets(evaluation.reason),
                    permission_level=evaluation.required_level,
                    permission_decision=PermissionOutcome.DENY,
                    approval_id=context.approval_id,
                    status="denied",
                    project_id=context.project_id,
                    task_id=context.task_id,
                    execution_id=context.execution_id,
                )
            )
            raise ToolPermissionDeniedError(
                evaluation.reason,
                tool_id=tool_id,
                action=action,
                agent_id=context.agent_id,
            )

        if evaluation.outcome == PermissionOutcome.REQUIRE_APPROVAL:
            await self.history_store.record_start(
                ToolExecutionRecord(
                    invocation_id=context.invocation_id,
                    calling_agent=context.agent_id,
                    tool_id=tool_id,
                    action=action,
                    sanitized_input=sanitized_input,
                    started_at=started_at,
                    permission_level=evaluation.required_level,
                    permission_decision=PermissionOutcome.REQUIRE_APPROVAL,
                    approval_id=evaluation.approval_id,
                    status="waiting_approval",
                    project_id=context.project_id,
                    task_id=context.task_id,
                    execution_id=context.execution_id,
                )
            )
            raise ToolApprovalRequiredError(
                approval_id=evaluation.approval_id or "",
                tool_id=tool_id,
                action=action,
                resource=evaluation.resource,
                reason=evaluation.reason,
                arguments_hash=evaluation.arguments_hash,
            )

        await self.history_store.record_start(
            ToolExecutionRecord(
                invocation_id=context.invocation_id,
                calling_agent=context.agent_id,
                tool_id=tool_id,
                action=action,
                sanitized_input=sanitized_input,
                started_at=started_at,
                permission_level=evaluation.required_level,
                permission_decision=PermissionOutcome.ALLOW,
                approval_id=evaluation.approval_id,
                status="running",
                project_id=context.project_id,
                task_id=context.task_id,
                execution_id=context.execution_id,
            )
        )

        effective_timeout = context.timeout_seconds or tool_def.timeout_seconds
        exec_context = context.model_copy(
            update={"approval_verified": bool(evaluation.approval_id)}
        )
        try:
            result = await asyncio.wait_for(
                tool.execute(action, arguments, exec_context),
                timeout=effective_timeout,
            )
        except (TimeoutError, ToolTimeoutError) as exc:
            duration_ms = int((time.perf_counter() - started_perf) * 1000)
            msg = redact_secrets(str(exc)) or f"Tool '{tool_id}:{action}' timed out."
            await self.history_store.record_completion(
                context.invocation_id,
                ended_at=_utc_now(),
                duration_ms=duration_ms,
                exit_code=124,
                output_reference=None,
                output_summary=None,
                error=msg,
                status="timed_out",
            )
            if isinstance(exc, ToolTimeoutError):
                raise
            raise ToolTimeoutError(msg, timeout_seconds=effective_timeout) from exc
        except ValidationError as exc:
            duration_ms = int((time.perf_counter() - started_perf) * 1000)
            safe_err = redact_secrets(str(exc))
            await self.history_store.record_completion(
                context.invocation_id,
                ended_at=_utc_now(),
                duration_ms=duration_ms,
                exit_code=1,
                output_reference=None,
                output_summary=None,
                error=safe_err,
                status="failed",
            )
            raise ToolValidationError(safe_err) from exc
        except ToolError as exc:
            duration_ms = int((time.perf_counter() - started_perf) * 1000)
            exit_code = int(getattr(exc, "exit_code", 1))
            await self.history_store.record_completion(
                context.invocation_id,
                ended_at=_utc_now(),
                duration_ms=duration_ms,
                exit_code=exit_code,
                output_reference=None,
                output_summary=None,
                error=redact_secrets(str(exc)),
                status="failed",
            )
            raise
        except Exception as exc:
            duration_ms = int((time.perf_counter() - started_perf) * 1000)
            safe_err = redact_secrets(str(exc))
            await self.history_store.record_completion(
                context.invocation_id,
                ended_at=_utc_now(),
                duration_ms=duration_ms,
                exit_code=1,
                output_reference=None,
                output_summary=None,
                error=safe_err,
                status="failed",
            )
            raise ToolExecutionError(safe_err) from exc

        duration_ms = int((time.perf_counter() - started_perf) * 1000)
        final_status = (
            "timed_out" if result.timed_out else ("completed" if result.success else "failed")
        )
        await self.history_store.record_completion(
            context.invocation_id,
            ended_at=_utc_now(),
            duration_ms=duration_ms,
            exit_code=result.exit_code,
            output_reference=result.output_reference,
            output_summary=redact_secrets(result.output),
            error=redact_secrets(result.error) if result.error is not None else None,
            status=final_status,
        )
        return result.model_copy(update={"duration_ms": result.duration_ms or duration_ms})


def create_default_registry(
    *,
    sandbox_manager: SandboxManagerProtocol | None = None,
    git_runner: GitRunner | None = None,
    browser_backend: BrowserBackend | None = None,
    github_adapter: GitHubAdapter | None = None,
    database_adapter: DatabaseAdapter | None = None,
    web_research_adapter: WebResearchAdapter | None = None,
    allowed_domains: list[str] | None = None,
    allowed_download_domains: list[str] | None = None,
    allowed_clone_domains: list[str] | None = None,
    allow_localhost: bool = False,
    max_download_bytes: int = DEFAULT_MAX_DOWNLOAD_BYTES,
) -> ToolRegistry:
    """Create a ToolRegistry populated with all 8 canonical Nexus OS tools."""
    effective_git_runner: GitRunner = (
        git_runner
        if git_runner is not None
        else (
            SandboxGitRunner(sandbox_manager)
            if sandbox_manager is not None
            else LocalSafeGitRunner()
        )
    )
    registry = ToolRegistry()
    registry.register(FilesystemTool())
    registry.register(TerminalTool(sandbox_manager=sandbox_manager))
    registry.register(
        GitTool(runner=effective_git_runner, allowed_clone_domains=allowed_clone_domains)
    )
    registry.register(
        BrowserTool(
            backend=browser_backend,
            allowed_domains=allowed_domains,
            allowed_download_domains=allowed_download_domains,
            allow_localhost=allow_localhost,
            max_download_bytes=max_download_bytes,
        )
    )
    registry.register(GitHubTool(adapter=github_adapter))
    registry.register(DockerTool(sandbox_manager=sandbox_manager))
    registry.register(DatabaseTool(adapter=database_adapter))
    registry.register(
        WebResearchTool(adapter=web_research_adapter, allowed_domains=allowed_domains)
    )
    return registry
