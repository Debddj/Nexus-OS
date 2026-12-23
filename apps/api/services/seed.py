"""Nexus OS — Default data seeding helpers for agents and initial records."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from database.models import Agent
except ImportError:  # pragma: no cover
    from apps.api.database.models import Agent

DEFAULT_AGENTS: list[dict[str, object]] = [
    {
        "slug": "ceo",
        "name": "CEO Agent",
        "role": "orchestrator",
        "description": "High-level orchestrator coordinating goals and specialist agents",
        "default_model_id": "claude-opus-4",
        "allowed_tools": ["delegate", "plan", "approve"],
    },
    {
        "slug": "planner",
        "name": "Planner",
        "role": "planner",
        "description": "Breaks complex initiatives into structured dependency task graphs",
        "default_model_id": "claude-sonnet-4",
        "allowed_tools": ["read", "plan", "task_create"],
    },
    {
        "slug": "coder",
        "name": "Coding Agent",
        "role": "engineer",
        "description": "Code generation, refactoring, and automated test authoring",
        "default_model_id": "claude-sonnet-4",
        "allowed_tools": ["read", "write", "shell", "test"],
    },
    {
        "slug": "researcher",
        "name": "Research Agent",
        "role": "researcher",
        "description": "Deep technical research, synthesis, and knowledge extraction",
        "default_model_id": "gpt-4o",
        "allowed_tools": ["search", "fetch", "memory_write"],
    },
    {
        "slug": "debugger",
        "name": "Debugger",
        "role": "debugger",
        "description": "Root-cause analysis, log inspection, and defect resolution",
        "default_model_id": "claude-sonnet-4",
        "allowed_tools": ["read", "shell", "test"],
    },
    {
        "slug": "reviewer",
        "name": "Code Reviewer",
        "role": "reviewer",
        "description": "Code quality, security posture, and architectural compliance review",
        "default_model_id": "claude-sonnet-4",
        "allowed_tools": ["read", "diff", "lint"],
    },
    {
        "slug": "terminal-agent",
        "name": "Terminal Agent",
        "role": "operator",
        "description": "Sandboxed shell and environment diagnostics execution",
        "default_model_id": "claude-haiku-3.5",
        "allowed_tools": ["shell"],
    },
]


async def ensure_default_agents(db: AsyncSession) -> list[Agent]:
    """Idempotently ensure the built-in Nexus OS agents exist in the database."""
    result = await db.execute(select(Agent))
    existing_by_slug = {agent.slug: agent for agent in result.scalars().all()}

    created = False
    for spec in DEFAULT_AGENTS:
        slug = str(spec["slug"])
        if slug not in existing_by_slug:
            agent = Agent(
                slug=slug,
                name=str(spec["name"]),
                role=str(spec["role"]),
                description=str(spec["description"]),
                default_model_id=str(spec["default_model_id"]),
                allowed_tools=list(spec["allowed_tools"]),  # type: ignore[arg-type]
                is_enabled=True,
                status="idle",
                scope="system",
            )
            db.add(agent)
            existing_by_slug[slug] = agent
            created = True

    if created:
        await db.flush()

    return list(existing_by_slug.values())
