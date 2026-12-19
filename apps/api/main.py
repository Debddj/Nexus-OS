"""
═══════════════════════════════════════════════════════════════
NEXUS OS — FastAPI Backend Entry Point
═══════════════════════════════════════════════════════════════
"""

from __future__ import annotations

import asyncio
import logging
import sys
from contextlib import asynccontextmanager, suppress
from pathlib import Path

# Ensure repository root is importable when running from apps/api
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from auth.service import ensure_admin_user
from config import settings
from database import db_manager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from routers import (
    agents,
    approvals,
    auth,
    automations,
    budgets,
    chat,
    dashboards,
    events,
    factory,
    knowledge,
    mcp,
    memory,
    models,
    notes,
    orchestration,
    projects,
    search,
    terminal,
    tools,
    workflows,
)
from routers import (
    settings as settings_router,
)
from schemas import HealthResponse
from services import (
    ensure_default_agents,
    ensure_default_budgets,
    get_health_payload,
    model_service,
    terminal_session_manager,
)
from sqlalchemy.exc import SQLAlchemyError

logger = logging.getLogger("nexus.api")


async def _terminal_ttl_cleanup_loop(interval_seconds: float = 30.0) -> None:
    """Periodically prune expired terminal sandbox sessions."""
    while True:
        await asyncio.sleep(interval_seconds)
        try:
            await terminal_session_manager.cleanup_expired_sessions()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover
            logger.warning("Periodic terminal TTL cleanup failed: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage startup and shutdown of shared database and backend services."""
    await db_manager.startup()
    try:
        async with db_manager.session() as db:
            admin = await ensure_admin_user(db)
            await ensure_default_agents(db)
            await ensure_default_budgets(db, owner_id=admin.id)
            await model_service.sync_discovered_models(
                db,
                include_remote=False,
                owner_id=admin.id,
            )
    except SQLAlchemyError as exc:
        # Allow app startup before Alembic migrations have run on an empty DB.
        logger.warning("Skipping startup bootstrap seed (database may need migration): %s", exc)

    model_service.start_health_loop(db_manager)
    terminal_cleanup_task = asyncio.create_task(
        _terminal_ttl_cleanup_loop(),
        name="nexus-terminal-ttl-cleanup",
    )
    try:
        yield
    finally:
        terminal_cleanup_task.cancel()
        with suppress(asyncio.CancelledError):
            await terminal_cleanup_task
        await terminal_session_manager.shutdown()
        await model_service.stop_health_loop()
        await db_manager.shutdown()


app = FastAPI(
    title="Nexus OS API",
    description="Personal Agentic AI Operating System — Backend",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
)

# ── CORS ──────────────────────────────────────────────────────
_allowed_origins = list(
    dict.fromkeys(
        [
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            f"http://localhost:{settings.NEXUS_WEB_PORT}",
            f"http://127.0.0.1:{settings.NEXUS_WEB_PORT}",
        ]
    )
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Routers ───────────────────────────────────────────────────
API_PREFIX = "/api/v1"

app.include_router(auth.router, prefix=f"{API_PREFIX}/auth", tags=["Auth"])
app.include_router(events.router, prefix=f"{API_PREFIX}/events", tags=["Events"])
app.include_router(approvals.router, prefix=f"{API_PREFIX}/approvals", tags=["Approvals"])
app.include_router(budgets.router, prefix=f"{API_PREFIX}/budgets", tags=["Budgets"])
app.include_router(chat.router, prefix=f"{API_PREFIX}/chat", tags=["Chat"])
app.include_router(models.router, prefix=f"{API_PREFIX}/models", tags=["Models"])
app.include_router(agents.router, prefix=f"{API_PREFIX}/agents", tags=["Agents"])
app.include_router(
    orchestration.router,
    prefix=f"{API_PREFIX}/orchestration",
    tags=["Orchestration"],
)
app.include_router(
    factory.router,
    prefix=f"{API_PREFIX}/factory",
    tags=["Software Factory"],
)
app.include_router(
    workflows.router,
    prefix=f"{API_PREFIX}/workflows",
    tags=["Durable Workflows"],
)
app.include_router(memory.router, prefix=f"{API_PREFIX}/memory", tags=["Memory"])
app.include_router(knowledge.router, prefix=f"{API_PREFIX}/knowledge", tags=["Knowledge"])
app.include_router(projects.router, prefix=f"{API_PREFIX}/projects", tags=["Projects"])
app.include_router(terminal.router, prefix=f"{API_PREFIX}/terminal", tags=["Terminal"])
app.include_router(tools.router, prefix=f"{API_PREFIX}/tools", tags=["Tools"])
app.include_router(automations.router, prefix=f"{API_PREFIX}/automations", tags=["Automations"])
app.include_router(mcp.router, prefix=f"{API_PREFIX}/mcp", tags=["MCP"])
app.include_router(notes.router, prefix=f"{API_PREFIX}/notes", tags=["Notes"])
app.include_router(search.router, prefix=f"{API_PREFIX}/search", tags=["Search"])
app.include_router(dashboards.router, prefix=f"{API_PREFIX}/dashboards", tags=["Dashboards"])
app.include_router(settings_router.router, prefix=f"{API_PREFIX}/settings", tags=["Settings"])


# ── Health Check ──────────────────────────────────────────────
@app.get("/health", response_model=HealthResponse)
async def health_check() -> dict:
    return await get_health_payload()


@app.get("/")
async def root() -> dict:
    return {
        "name": "Nexus OS API",
        "version": "0.1.0",
        "docs": "/api/docs",
    }
