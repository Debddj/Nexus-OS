"""Nexus OS — Typed schema stubs and adapter protocols for external tools."""

from __future__ import annotations

from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from packages.tools.browser import validate_browser_url
from packages.tools.exceptions import ToolAdapterNotConfiguredError, ToolValidationError
from packages.tools.schemas import (
    BaseTool,
    ExecutionEnvironment,
    PermissionLevel,
    ToolActionSpec,
    ToolApprovalPolicy,
    ToolDefinition,
    ToolErrorPolicy,
    ToolExecutionContext,
    ToolResult,
)

# ---------------------------------------------------------------------------
# GitHub Tool + Adapter Protocol
# ---------------------------------------------------------------------------


class GitHubAdapter(Protocol):
    async def execute_action(
        self, action: str, arguments: dict[str, Any]
    ) -> dict[str, Any]: ...


class GitHubInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal[
        "get_issue",
        "get_pr",
        "list_prs",
        "create_pr",
        "merge_pr",
        "push_branch",
        "comment",
    ]
    owner: str = Field(min_length=1)
    repo: str = Field(min_length=1)
    issue_number: int | None = Field(default=None, ge=1)
    pr_number: int | None = Field(default=None, ge=1)
    state: Literal["open", "closed", "all"] = "open"
    title: str | None = None
    body: str | None = None
    head: str | None = None
    base: str | None = None
    branch: str | None = None
    merge_method: Literal["merge", "squash", "rebase"] = "squash"


class GitHubOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str
    owner: str
    repo: str
    data: dict[str, Any] | list[dict[str, Any]] = Field(default_factory=dict)


class GitHubTool(BaseTool):
    """Typed GitHub integration tool delegating to an optional GitHubAdapter."""

    def __init__(self, adapter: GitHubAdapter | None = None) -> None:
        self._adapter = adapter
        self.definition = ToolDefinition(
            identifier="github",
            description="Interact with GitHub issues, pull requests, branches, and comments.",
            input_schema=GitHubInput.model_json_schema(),
            output_schema=GitHubOutput.model_json_schema(),
            permission_requirements=PermissionLevel.SENSITIVE,
            action_permissions={
                "get_issue": PermissionLevel.READ,
                "get_pr": PermissionLevel.READ,
                "list_prs": PermissionLevel.READ,
                "create_pr": PermissionLevel.SENSITIVE,
                "merge_pr": PermissionLevel.SENSITIVE,
                "push_branch": PermissionLevel.SENSITIVE,
                "comment": PermissionLevel.SENSITIVE,
            },
            execution_environment=ExecutionEnvironment.EXTERNAL_ADAPTER,
            timeout_seconds=30,
            error_handling=ToolErrorPolicy(
                retryable=True,
                max_retries=2,
                fail_closed=True,
                error_codes=["TOOL_ADAPTER_NOT_CONFIGURED", "TOOL_VALIDATION_ERROR"],
            ),
            approval_requirements=ToolApprovalPolicy(
                requires_approval=True,
                approval_actions=["create_pr", "merge_pr", "push_branch", "comment"],
                reason_template="GitHub write action '{action}' on '{resource}' requires approval.",
            ),
            actions={
                "get_issue": ToolActionSpec(
                    action="get_issue", permission_level=PermissionLevel.READ
                ),
                "get_pr": ToolActionSpec(action="get_pr", permission_level=PermissionLevel.READ),
                "list_prs": ToolActionSpec(
                    action="list_prs", permission_level=PermissionLevel.READ
                ),
                "create_pr": ToolActionSpec(
                    action="create_pr",
                    permission_level=PermissionLevel.SENSITIVE,
                    requires_approval=True,
                ),
                "merge_pr": ToolActionSpec(
                    action="merge_pr",
                    permission_level=PermissionLevel.SENSITIVE,
                    requires_approval=True,
                ),
                "push_branch": ToolActionSpec(
                    action="push_branch",
                    permission_level=PermissionLevel.SENSITIVE,
                    requires_approval=True,
                ),
                "comment": ToolActionSpec(
                    action="comment",
                    permission_level=PermissionLevel.SENSITIVE,
                    requires_approval=True,
                ),
            },
        )

    def resolve_resource(self, action: str, arguments: dict[str, Any]) -> str:
        owner = arguments.get("owner", "")
        repo = arguments.get("repo", "")
        if owner and repo:
            return f"github:{owner}/{repo}:{action}"
        return f"github:{action}"

    async def execute(
        self,
        action: str,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult:
        if action not in self.definition.action_permissions:
            raise ToolValidationError(f"Unsupported github action '{action}'.")
        params = GitHubInput.model_validate({"action": action, **arguments})
        if self._adapter is None:
            raise ToolAdapterNotConfiguredError(
                tool_id=self.definition.identifier,
                action=action,
                adapter_interface="GitHubAdapter",
            )
        payload = await self._adapter.execute_action(action, params.model_dump(exclude={"action"}))
        return ToolResult(
            invocation_id=context.invocation_id,
            tool_id=self.definition.identifier,
            action=action,
            success=True,
            output={
                "action": action,
                "owner": params.owner,
                "repo": params.repo,
                "data": payload,
            },
        )


# ---------------------------------------------------------------------------
# Database Tool + Adapter Protocol
# ---------------------------------------------------------------------------


class DatabaseAdapter(Protocol):
    async def execute_action(
        self, action: str, arguments: dict[str, Any]
    ) -> dict[str, Any]: ...


class DatabaseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["query_readonly", "inspect_schema", "execute_mutation", "migrate"]
    connection_name: str = "default"
    sql: str | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    table_name: str | None = None
    migration_id: str | None = None
    limit: int = Field(default=100, ge=1, le=5000)


class DatabaseOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str
    connection_name: str
    rows: list[dict[str, Any]] = Field(default_factory=list)
    schema_info: dict[str, Any] = Field(default_factory=dict)
    affected_rows: int = 0


class DatabaseTool(BaseTool):
    """Typed Database inspection and query tool delegating to an optional DatabaseAdapter."""

    def __init__(self, adapter: DatabaseAdapter | None = None) -> None:
        self._adapter = adapter
        self.definition = ToolDefinition(
            identifier="database",
            description="Inspect database schemas, run read-only queries, and execute mutations.",
            input_schema=DatabaseInput.model_json_schema(),
            output_schema=DatabaseOutput.model_json_schema(),
            permission_requirements=PermissionLevel.SENSITIVE,
            action_permissions={
                "query_readonly": PermissionLevel.READ,
                "inspect_schema": PermissionLevel.READ,
                "execute_mutation": PermissionLevel.SENSITIVE,
                "migrate": PermissionLevel.SENSITIVE,
            },
            execution_environment=ExecutionEnvironment.EXTERNAL_ADAPTER,
            timeout_seconds=30,
            error_handling=ToolErrorPolicy(
                retryable=False,
                max_retries=0,
                fail_closed=True,
                error_codes=["TOOL_ADAPTER_NOT_CONFIGURED", "TOOL_VALIDATION_ERROR"],
            ),
            approval_requirements=ToolApprovalPolicy(
                requires_approval=True,
                approval_actions=["execute_mutation", "migrate"],
                reason_template=(
                    "Database mutation action '{action}' on '{resource}' requires approval."
                ),
            ),
            actions={
                "query_readonly": ToolActionSpec(
                    action="query_readonly", permission_level=PermissionLevel.READ
                ),
                "inspect_schema": ToolActionSpec(
                    action="inspect_schema", permission_level=PermissionLevel.READ
                ),
                "execute_mutation": ToolActionSpec(
                    action="execute_mutation",
                    permission_level=PermissionLevel.SENSITIVE,
                    requires_approval=True,
                ),
                "migrate": ToolActionSpec(
                    action="migrate",
                    permission_level=PermissionLevel.SENSITIVE,
                    requires_approval=True,
                ),
            },
        )

    def resolve_resource(self, action: str, arguments: dict[str, Any]) -> str:
        conn = arguments.get("connection_name", "default")
        return f"database:{conn}:{action}"

    async def execute(
        self,
        action: str,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult:
        if action not in self.definition.action_permissions:
            raise ToolValidationError(f"Unsupported database action '{action}'.")
        params = DatabaseInput.model_validate({"action": action, **arguments})
        if self._adapter is None:
            raise ToolAdapterNotConfiguredError(
                tool_id=self.definition.identifier,
                action=action,
                adapter_interface="DatabaseAdapter",
            )
        payload = await self._adapter.execute_action(action, params.model_dump(exclude={"action"}))
        return ToolResult(
            invocation_id=context.invocation_id,
            tool_id=self.definition.identifier,
            action=action,
            success=True,
            output={"action": action, "connection_name": params.connection_name, **payload},
        )


# ---------------------------------------------------------------------------
# Web Research Tool + Adapter Protocol
# ---------------------------------------------------------------------------


class WebResearchAdapter(Protocol):
    async def execute_action(
        self, action: str, arguments: dict[str, Any]
    ) -> dict[str, Any]: ...


class WebResearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["search", "fetch_page"]
    query: str | None = None
    url: str | None = None
    max_results: int = Field(default=10, ge=1, le=50)
    include_raw_text: bool = False


class WebResearchOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str
    results: list[dict[str, Any]] = Field(default_factory=list)
    content: str | None = None
    url: str | None = None


class WebResearchTool(BaseTool):
    """Typed web search and page-fetch tool delegating to an optional WebResearchAdapter."""

    def __init__(
        self,
        adapter: WebResearchAdapter | None = None,
        *,
        allowed_domains: list[str] | None = None,
    ) -> None:
        self._adapter = adapter
        self._allowed_domains = allowed_domains
        self.definition = ToolDefinition(
            identifier="web_research",
            description="Search the web and fetch sanitized page content for technical research.",
            input_schema=WebResearchInput.model_json_schema(),
            output_schema=WebResearchOutput.model_json_schema(),
            permission_requirements=PermissionLevel.READ,
            action_permissions={
                "search": PermissionLevel.READ,
                "fetch_page": PermissionLevel.READ,
            },
            execution_environment=ExecutionEnvironment.EXTERNAL_ADAPTER,
            timeout_seconds=30,
            error_handling=ToolErrorPolicy(
                retryable=True,
                max_retries=2,
                fail_closed=True,
                error_codes=[
                    "TOOL_ADAPTER_NOT_CONFIGURED",
                    "SSRF_BLOCKED",
                    "DOMAIN_NOT_ALLOWED",
                    "TOOL_VALIDATION_ERROR",
                ],
            ),
            approval_requirements=ToolApprovalPolicy(
                requires_approval=False,
                approval_actions=[],
                reason_template="Web research action '{action}' requires approval.",
            ),
            actions={
                "search": ToolActionSpec(action="search", permission_level=PermissionLevel.READ),
                "fetch_page": ToolActionSpec(
                    action="fetch_page", permission_level=PermissionLevel.READ
                ),
            },
        )

    def resolve_resource(self, action: str, arguments: dict[str, Any]) -> str:
        if action == "fetch_page" and arguments.get("url"):
            return str(arguments["url"])
        if action == "search" and arguments.get("query"):
            return f"web_research:search:{str(arguments['query'])[:60]}"
        return f"web_research:{action}"

    async def execute(
        self,
        action: str,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult:
        if action not in self.definition.action_permissions:
            raise ToolValidationError(f"Unsupported web_research action '{action}'.")
        params = WebResearchInput.model_validate({"action": action, **arguments})
        if action == "fetch_page":
            if not params.url:
                raise ToolValidationError("fetch_page requires 'url'.")
            validate_browser_url(params.url, allowed_domains=self._allowed_domains)
        elif action == "search" and not params.query:
            raise ToolValidationError("search requires 'query'.")

        if self._adapter is None:
            raise ToolAdapterNotConfiguredError(
                tool_id=self.definition.identifier,
                action=action,
                adapter_interface="WebResearchAdapter",
            )
        payload = await self._adapter.execute_action(action, params.model_dump(exclude={"action"}))
        return ToolResult(
            invocation_id=context.invocation_id,
            tool_id=self.definition.identifier,
            action=action,
            success=True,
            output={"action": action, **payload},
        )
