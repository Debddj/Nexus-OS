"""
═══════════════════════════════════════════════════════════════
NEXUS OS — FastAPI Backend Entry Point
═══════════════════════════════════════════════════════════════
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from config import settings
from routers import (
    chat,
    models,
    agents,
    memory,
    knowledge,
    projects,
    terminal,
    automations,
    mcp,
    notes,
    search,
    dashboards,
    settings as settings_router,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown events."""
    # ── Startup ──
    print("🧠 Nexus OS API starting...")
    print(f"   Environment: {settings.NEXUS_ENV}")
    print(f"   Database: {settings.DATABASE_URL[:30]}...")
    # TODO: Initialize database connections, Redis, Neo4j, Qdrant
    yield
    # ── Shutdown ──
    print("🧠 Nexus OS API shutting down...")
    # TODO: Close connections gracefully


app = FastAPI(
    title="Nexus OS API",
    description="Personal Agentic AI Operating System — Backend",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
)

# ── CORS ──────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],  # Next.js dev server
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Routers ───────────────────────────────────────────────────
API_PREFIX = "/api/v1"

app.include_router(chat.router, prefix=f"{API_PREFIX}/chat", tags=["Chat"])
app.include_router(models.router, prefix=f"{API_PREFIX}/models", tags=["Models"])
app.include_router(agents.router, prefix=f"{API_PREFIX}/agents", tags=["Agents"])
app.include_router(memory.router, prefix=f"{API_PREFIX}/memory", tags=["Memory"])
app.include_router(knowledge.router, prefix=f"{API_PREFIX}/knowledge", tags=["Knowledge"])
app.include_router(projects.router, prefix=f"{API_PREFIX}/projects", tags=["Projects"])
app.include_router(terminal.router, prefix=f"{API_PREFIX}/terminal", tags=["Terminal"])
app.include_router(automations.router, prefix=f"{API_PREFIX}/automations", tags=["Automations"])
app.include_router(mcp.router, prefix=f"{API_PREFIX}/mcp", tags=["MCP"])
app.include_router(notes.router, prefix=f"{API_PREFIX}/notes", tags=["Notes"])
app.include_router(search.router, prefix=f"{API_PREFIX}/search", tags=["Search"])
app.include_router(dashboards.router, prefix=f"{API_PREFIX}/dashboards", tags=["Dashboards"])
app.include_router(settings_router.router, prefix=f"{API_PREFIX}/settings", tags=["Settings"])


from schemas import HealthResponse
from services import get_health_payload


# ── Health Check ──────────────────────────────────────────────
@app.get("/health", response_model=HealthResponse)
async def health_check():
    return get_health_payload()


@app.get("/")
async def root():
    return {
        "name": "Nexus OS API",
        "version": "0.1.0",
        "docs": "/api/docs",
    }
