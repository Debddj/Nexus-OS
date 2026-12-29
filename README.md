# Nexus OS

**A self-hosted, model-agnostic agentic AI workspace for orchestrating models, agents, tools, and software delivery from one control plane.**

[![Release](https://img.shields.io/badge/release-v0.1.0-2563eb?style=flat-square)](https://github.com/Debddj/Nexus-OS/tree/v0.1.0)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Next.js](https://img.shields.io/badge/Next.js-15-000000?style=flat-square&logo=nextdotjs&logoColor=white)](https://nextjs.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.7%2B-3178C6?style=flat-square&logo=typescript&logoColor=white)](https://www.typescriptlang.org/)
[![Docker Compose](https://img.shields.io/badge/Docker%20Compose-ready-2496ED?style=flat-square&logo=docker&logoColor=white)](https://docs.docker.com/compose/)

Nexus OS is a full-stack monorepo for running AI agents against real tools, real repositories, and real execution environments. It combines a Next.js 15 workspace, a FastAPI gateway, LiteLLM-based model routing, LangGraph orchestration, governed tool execution in Docker sandboxes, a multi-agent Software Factory, and durable workflow automation.

The architecture keeps the **Control Plane** (auth, planning, policy, approvals, and state) separate from the **Execution Plane** (sandboxed tools, terminal sessions, git worktrees, and tests). Side-effectful actions are permission-checked, approval-gated when required, and recorded for audit.

## Highlights

- **Model routing and budgets** - Route across OpenAI, Anthropic, Google Gemini, NVIDIA NIM, and local Ollama models through LiteLLM, with model discovery, live health checks, latency-based routing, fallbacks, Redis response caching, multi-scope budgets, usage telemetry, and benchmark runs.
- **Agents and orchestration** - Intent classification, plan generation, LangGraph flows with clarification and approval interrupts, a dynamic agent runtime, and a 17-agent registry covering engineering, QA, security, and delivery roles.
- **Governed tool execution** - Eight built-in tools (filesystem, terminal, Docker, Git, GitHub, browser, database, and web research) behind fail-closed permission policies, single-use approvals, path jailing, SSRF protections, secret redaction, and Docker-isolated sandboxes.
- **Software Factory** - Turn a product request into a PRD and architecture, a task DAG, worktree-isolated parallel implementation, language-aware test execution, repair loops, QA/review/security gates, and a packaged delivery artifact set.
- **Durable workflows** - PostgreSQL-backed workflow execution with checkpoints, pause/resume, typed error classification and recovery, crash recovery, and scheduled or event-driven triggers.
- **Personalised memory and knowledge management** - Persistent personal, episodic, semantic, procedural, and project memories stored in PostgreSQL with pgvector hybrid retrieval; approval-gated inferred memories, verified-only procedural capture, source provenance, duplicate/contradiction consolidation with user resolution, project and task knowledge sync, and a dashboard for browsing, editing, exporting, and auto-capture settings.
- **Real-time workspace** - Authenticated chat, streaming events, terminal I/O, and notifications in a Next.js dashboard with a command palette, visual workflow editor, Monaco editor, and xterm terminal.

## Architecture

```mermaid
flowchart TB
    subgraph Client["Workspace"]
        Web["Next.js 15 Web App<br/>Chat · Dashboards · Terminal · Workflows"]
    end

    subgraph Control["Control Plane"]
        API["FastAPI Gateway<br/>Auth · REST · WebSockets"]
        Worker["Worker Runtime<br/>Orchestration · LangGraph · Durable Workflows"]
        Memory["Memory Manager<br/>Personal · Project · Procedural · pgvector"]
        API --> Worker
        API --> Memory
        Worker --> Memory
    end

    subgraph Execution["Execution Plane"]
        Tools["Tool Registry<br/>Filesystem · Git · Browser · Terminal · Docker"]
        Sandbox["Docker Sandboxes"]
        Tools --> Sandbox
    end

    subgraph Models["Model Layer"]
        LiteLLM["LiteLLM Proxy<br/>Routing · Fallbacks · Caching"]
        Providers["OpenAI · Anthropic · Gemini<br/>NVIDIA NIM · Ollama"]
        LiteLLM --> Providers
    end

    PG[("PostgreSQL 16 + pgvector<br/>State · Audit · Workflows · Memories")]
    Redis[("Redis 7<br/>Cache · Queues")]

    Web -->|"HTTPS / WebSocket"| API
    API --> PG
    Worker --> PG
    Memory --> PG
    Worker --> Tools
    API --> LiteLLM
    Worker --> LiteLLM
    LiteLLM --> Redis
    Worker --> Redis
```

- **Control Plane:** FastAPI owns authentication, CORS/Origin enforcement, budgets, and API contracts. The worker runtime owns intent classification, planning, LangGraph execution, durable workflow state, and the Software Factory.
- **Execution Plane:** Approved actions run through the tool registry with scoped permissions. Filesystem and Git operations are path-jailed; browser/research/network actions enforce SSRF protections; terminal and Docker workloads run inside resource-bounded sandboxes.
- **Model Layer:** LiteLLM proxies requests to configured providers with routing, retries, fallbacks, and Redis caching. PostgreSQL with pgvector stores durable state, messages, usage, budgets, approval records, audit logs, and memory embeddings for hybrid semantic/keyword retrieval.

## Tech Stack

| Layer | Technologies |
| --- | --- |
| **Workspace** | Next.js 15 (App Router, Turbopack), React 19, TypeScript 5.7, Tailwind CSS 4, Zustand, React Three Fiber, React Flow, Monaco Editor, xterm.js, Recharts, Framer Motion |
| **API** | FastAPI, Pydantic v2, SQLAlchemy 2 (async), asyncpg, Alembic, Argon2id, WebSockets |
| **Agents and workflows** | LangGraph, LangChain, Celery, LiteLLM, OpenAI/Anthropic/Gemini/NVIDIA adapters, dynamic specialist runtime, durable workflow engine |
| **Infrastructure** | PostgreSQL 16 + pgvector (`pgvector/pgvector:pg16`), Redis 7.4, LiteLLM Proxy v1.113.5, Ollama (optional), Docker Compose |
| **Quality** | pytest, Ruff, mypy, TypeScript, ESLint, Next.js production build |

## Repository Structure

```text
Nexus OS/
├── apps/
│   ├── web/                  # Next.js 15 workspace UI, hooks, stores, API/WS clients
│   ├── api/                  # FastAPI gateway, auth, routers, services, Alembic migrations
│   ├── worker/               # Orchestration, graphs, durable workflows, Software Factory
│   └── voice/                # Voice session, STT/TTS, and barge-in interfaces
├── packages/
│   ├── agent_registry/       # Default specialist agents and capability profiles
│   ├── model_registry/       # Model catalog, discovery, health, routing
│   ├── provider_adapters/    # LiteLLM gateway and provider adapters
│   ├── contracts/            # Shared Pydantic contracts and realtime events
│   ├── execution_runtime/    # Execution policy, resource management, events
│   ├── evaluations/          # Evaluation suites, graders, benchmark runner
│   ├── sandbox/              # Docker-backed execution and interactive PTY sessions
│   ├── tools/                # Tool registry, permissions, redaction, 8 built-in tools
│   ├── memory/               # Memory manager: classification, embedding, retrieval, consolidation, approvals
│   ├── mcp/                  # MCP configuration models
│   └── media/                # Media asset models
├── infrastructure/
│   ├── docker/               # Development and production Compose manifests
│   ├── database/             # PostgreSQL baseline schema
│   ├── litellm/              # LiteLLM model routing configuration
│   ├── monitoring/           # Observability placeholders
│   └── deployment/           # Deployment notes
├── docs/phase-0/             # Architecture, requirements, standards, and setup docs
├── tests/                    # Python unit, integration, API, and live sandbox tests
├── workspaces/projects/      # Project workspaces (gitignored runtime data)
├── storage/                  # Assets, documents, and generated exports
├── .env.example              # Environment template
└── package.json              # Turborepo and backing-service scripts
```

## Getting Started

### Prerequisites

- **Node.js** `>= 20.0.0` and **pnpm** `9.15.0`
- **Python** `>= 3.11`
- **Docker Engine** with **Docker Compose v2**
- **Git**

### 1. Configure environment variables

```bash
git clone https://github.com/Debddj/Nexus-OS.git
cd Nexus-OS
cp .env.example .env
```

Review `.env` before starting services. The values in `.env.example` are local-development placeholders; when `NEXUS_ENV` is not a development/test value, the API refuses to start with weak or default secrets. See [Configuration](#configuration) and [.env.example](.env.example) for the full list.

### 2. Start backing services

```bash
# PostgreSQL 16 with pgvector, Redis 7.4, and LiteLLM Proxy
pnpm docker:up

# Optional: also start Ollama for local models
pnpm docker:up:local
```

Fresh Compose volumes initialize PostgreSQL from [infrastructure/database/schema.sql](infrastructure/database/schema.sql). Use one initialization path per database:

- **Fresh Compose volume:** initialized automatically from `schema.sql`. Do not run Alembic `upgrade` against a `schema.sql`-initialized database.
- **Empty externally managed PostgreSQL database:** run Alembic migrations before starting the API:

  ```bash
  python -m alembic -c apps/api/alembic.ini upgrade head
  ```

### 3. Install dependencies

```bash
# Frontend workspace
pnpm install

# Python environment
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS / Linux:        source .venv/bin/activate

pip install -e "./apps/api[dev]"
pip install -e ./packages/contracts
```

### 4. Run the applications

Start the web workspace:

```bash
pnpm dev
```

In a second terminal, start the API from `apps/api`:

```bash
cd apps/api
uvicorn main:app --reload --port 8000
```

| Service | URL |
| --- | --- |
| **Web workspace** | `http://localhost:3000` |
| **API** | `http://localhost:8000` |
| **OpenAPI docs** | `http://localhost:8000/api/docs` |
| **Health check** | `http://localhost:8000/health` |

Sign in with the `NEXUS_ADMIN_EMAIL` and `NEXUS_ADMIN_PASSWORD` values configured in your `.env`.

### 5. Run verification checks

```bash
python -m pytest -q
pnpm type-check
pnpm lint
pnpm build
```

The full Python suite includes API, workflow, evaluation, database, and live Docker sandbox integration tests.

## Configuration

| Variable | Purpose |
| --- | --- |
| `NEXUS_ENV` | Runtime environment. Defaults to `development`; non-development values enable strict secret validation. |
| `NEXUS_SECRET_KEY` | Session/signing secret. Must be a unique 32+ character value outside development. |
| `NEXUS_ADMIN_EMAIL`, `NEXUS_ADMIN_PASSWORD`, `NEXUS_ADMIN_PASSWORD_HASH` | Bootstrap owner account. Prefer an Argon2id password hash in production. |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `DATABASE_URL` | PostgreSQL container settings and API connection string. Keep passwords in sync and percent-encode URL-reserved characters. |
| `LITELLM_MASTER_KEY`, `LITELLM_BASE_URL`, `LITELLM_PORT` | LiteLLM proxy authentication and endpoint. |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `NVIDIA_API_KEY`, `NVIDIA_BASE_URL`, `GEMINI_API_KEY` | Optional cloud provider credentials. Leave blank to use local Ollama models only. |
| `REDIS_URL`, `REDIS_PORT` | Redis endpoint and host port. |
| `NEXUS_ALLOWED_ORIGINS` | Comma-separated browser origins allowed for CORS and WebSocket connections. |
| `SESSION_COOKIE_SECURE` | Set `true` when serving over HTTPS. |
| `NEXT_PUBLIC_API_URL` | Browser-facing API base URL. Set before building the web app. |
| `NEXUS_WORKSPACES_ROOT`, `SANDBOX_*` | Project workspace root and Docker sandbox limits (image, CPU, memory, PIDs, timeout, network). |

## Production Deployment

`infrastructure/docker/docker-compose.prod.yml` provisions **backing services only**: PostgreSQL 16 with pgvector, Redis 7.4, LiteLLM Proxy, and optional Ollama. It does not build or run the FastAPI API or Next.js web app, and there are no production application container images yet.

Run the API and web processes on the host (or in your own orchestrator) behind a TLS-terminating reverse proxy. For host-launched processes, include the loopback-only access override:

```bash
docker compose \
  -f infrastructure/docker/docker-compose.prod.yml \
  -f infrastructure/docker/docker-compose.prod-host.yml up -d
```

Production checklist:

- Set `NEXUS_ENV=production` and replace every placeholder with a strong, unique secret.
- Set `NEXUS_SECRET_KEY` (32+ characters), a 12+ character `POSTGRES_PASSWORD` matching `DATABASE_URL`, and a 16+ character `LITELLM_MASTER_KEY`.
- Prefer `NEXUS_ADMIN_PASSWORD_HASH` (Argon2id) over a plaintext admin password.
- Set `NEXUS_ALLOWED_ORIGINS` to the deployed web origin(s) and `SESSION_COOKIE_SECURE=true` behind HTTPS.
- Set `NEXT_PUBLIC_API_URL` before running `pnpm --dir apps/web build`.
- Configure the reverse proxy for TLS and WebSocket upgrades on `/api/v1/chat/ws`, `/api/v1/events/ws`, and `/api/v1/terminal/ws/`.
- Terminal sessions require the API host to have the Docker CLI/daemon and the configured `SANDBOX_DEFAULT_IMAGE` available, with `NEXUS_WORKSPACES_ROOT` on persistent storage.

See [Production Deployment Notes](docs/phase-0/development-environment.md#6-production-deployment-notes) for the full procedure.

## Security Model

- **Fail-closed authorization:** Missing or ambiguous permission checks resolve to `deny` or `require_approval`. Approval bindings are single-use and bound to the invocation arguments.
- **Secret and origin hygiene:** Argon2id password hashing, HttpOnly sessions, CORS/WebSocket Origin allowlists, configuration guards against weak non-development secrets, and secret redaction in tool execution history.
- **Execution isolation:** Path-jailed filesystem and Git tools, symlink/traversal defenses, browser and network SSRF protections, and ephemeral Docker sandboxes with configurable CPU, memory, PID, timeout, and network limits.
- **Auditability:** Durable PostgreSQL records for conversations, agent runs, tool executions, approvals, budgets, model usage, evaluations, factory runs, and workflow checkpoints.

## Workspace Scripts

| Script | Description |
| --- | --- |
| `pnpm dev` | Start workspace dev servers through Turborepo |
| `pnpm build` | Build all workspace apps |
| `pnpm lint` | Lint workspaces |
| `pnpm type-check` | Run TypeScript type checking |
| `pnpm test` | Run workspace tests |
| `pnpm docker:up` | Start backing services (PostgreSQL, Redis, LiteLLM) |
| `pnpm docker:up:local` | Start backing services including optional Ollama |
| `pnpm docker:down` | Stop development backing services |
| `pnpm docker:logs` | Tail development service logs |
| `pnpm docker:prod:up` | Start production backing services only (no app containers) |
| `pnpm docker:prod:down` | Stop production backing services |
| `pnpm docker:prod:logs` | Tail production backing-service logs |

## Documentation

| Document | Contents |
| --- | --- |
| [Development Environment](docs/phase-0/development-environment.md) | Local setup, verification commands, and production deployment notes |
| [Architecture](docs/phase-0/architecture.md) | Control Plane / Execution Plane boundaries and request lifecycle |
| [System Requirements](docs/phase-0/system-requirements.md) | Subsystem capabilities, interfaces, failure behavior, and permissions |
| [Database Design](docs/phase-0/database-design.md) | Relational schema and persistence design |
| [Development Standards](docs/phase-0/development-standards.md) | Python, TypeScript, API, database, logging, and testing conventions |
| [Git Workflow](docs/phase-0/git-workflow.md) | Branching model and pre-merge quality gates |

## Project Status

Nexus OS `v0.1.0` is the first consolidated release, covering Phases 1-6 and full-stack hardening. Phase 7 adds the personalised memory and knowledge management system (`develop` branch): PostgreSQL + pgvector persistence, approval-gated extraction, hybrid retrieval, project/task memory sync, consolidation with contradiction resolution, and dashboard/settings controls. Active development happens on `develop`; `main` contains release-ready commits. Production Compose currently provisions backing services only, with API and web processes launched on the host as documented above.
