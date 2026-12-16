# Nexus OS

Personal Agentic AI Operating System — a full-stack monorepo combining a Next.js workspace interface, FastAPI backend, LangGraph worker runtime, real-time voice agent, shared Python packages, and a Dockerized infrastructure stack.

## Repository Structure

Managed as a **Turborepo** + **pnpm** workspace:

```text
Nexus OS/
├── apps/
│   ├── web/                  # Next.js 15 (app, components, features, hooks, services)
│   ├── api/                  # FastAPI backend (routers, auth, database, services, schemas, main.py)
│   ├── worker/               # Agentic worker runtime (orchestration, graphs, agents, execution, workflows)
│   └── voice/                # Real-time voice agent (sessions, stt, tts, interruption, agent.py)
├── packages/                 # Shared domain packages
│   ├── agent_registry/
│   ├── model_registry/
│   ├── memory/
│   ├── tools/
│   ├── mcp/
│   ├── sandbox/
│   ├── media/
│   ├── provider_adapters/
│   ├── contracts/
│   └── evaluations/
├── infrastructure/
│   ├── docker/               # Docker Compose stack
│   ├── database/             # Database migrations and init scripts
│   ├── litellm/              # LiteLLM proxy configuration (config.yaml)
│   ├── monitoring/           # Observability and alerting configs
│   └── deployment/           # Deployment manifests
├── workspaces/
│   └── projects/             # User workspace projects
├── storage/
│   ├── assets/               # Media and static assets
│   ├── documents/            # Ingested documents
│   └── exports/              # Generated exports
├── tests/                    # Cross-workspace tests
├── .env.example
├── package.json
├── pnpm-workspace.yaml
└── turbo.json
```

### Frontend (`apps/web`)
- **Framework:** Next.js 15 (`--turbopack`), React 19, TypeScript, Tailwind CSS v4, Zustand
- **UI & Visualization:** React Three Fiber / Three.js (`brain-scene`), React Flow (`@xyflow/react`), Recharts, Framer Motion, `cmdk` command palette, Lucide icons
- **Developer Tools:** Monaco Editor, xterm.js (`@xterm/xterm`)
- **Structure:** `app/` (15 dashboard views + boot screen), `components/`, `features/`, `hooks/`, `services/` (REST API & WebSocket clients), `lib/`, `stores/`, `types/`

### Backend (`apps/api`)
- **Framework:** FastAPI (`0.1.0`), Uvicorn, Pydantic Settings
- **Structure:** `routers/`, `auth/`, `database/`, `services/`, `schemas/`, `config.py`, `main.py`
- **API Routers (`/api/v1`):** `chat`, `models`, `agents`, `memory`, `knowledge`, `projects`, `terminal`, `automations`, `mcp`, `notes`, `search`, `dashboards`, `settings`
- **Docs & Health:** `/api/docs`, `/api/redoc`, `/health`

### Infrastructure (`infrastructure/`)
`infrastructure/docker/docker-compose.yml` provisions local backing services:
- **PostgreSQL 16** (`5432`)
- **Redis 7** (`6379`)
- **Neo4j 5 Community** with APOC (`7474`, `7687`)
- **Qdrant** (`6333`, `6334`)
- **RabbitMQ 3** with Management UI (`5672`, `15672`)
- **LiteLLM Proxy** (`4000`) configured via `infrastructure/litellm/config.yaml`
- **Ollama** (`11434`) for local model inference

## Prerequisites

- **Node.js** `>= 20.0.0`
- **pnpm** `9.15.0`
- **Python** `>= 3.11`
- **Docker** & **Docker Compose**

## Getting Started

1. **Configure environment variables:**

   ```bash
   cp .env.example .env
   ```

2. **Start backing infrastructure:**

   ```bash
   pnpm docker:up
   ```

3. **Install dependencies:**

   ```bash
   pnpm install
   ```

   For the FastAPI backend (`apps/api`):

   ```bash
   cd apps/api
   pip install -e ".[dev]"
   ```

4. **Run the development servers:**

   - **Frontend (`http://localhost:3000`):**

     ```bash
     pnpm dev
     ```

   - **Backend (`http://localhost:8000`):**

     ```bash
     cd apps/api
     uvicorn main:app --reload --port 8000
     ```

5. **Run tests:**

   ```bash
   pytest
   ```

## Workspace Scripts

| Script | Description |
| --- | --- |
| `pnpm dev` | Run workspace dev tasks via Turborepo |
| `pnpm build` | Build all workspace apps |
| `pnpm lint` | Run linters across workspaces |
| `pnpm type-check` | Run TypeScript type checking |
| `pnpm test` | Run workspace tests |
| `pnpm docker:up` | Start Docker Compose services in detached mode |
| `pnpm docker:down` | Stop Docker Compose services |
| `pnpm docker:logs` | Tail Docker Compose service logs |
