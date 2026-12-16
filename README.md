# Nexus OS

Personal Agentic AI Operating System — a full-stack monorepo combining a Next.js workspace interface, a FastAPI + LangGraph/LiteLLM backend, and a Dockerized multi-database infrastructure stack.

## Architecture

This repository is managed as a **Turborepo** + **pnpm** workspace:

```text
Nexus OS/
├── apps/
│   ├── web/                  # Next.js 15 (React 19, TypeScript, Tailwind CSS v4)
│   └── api/                  # FastAPI backend (Python >=3.11)
├── infrastructure/
│   └── docker/
│       ├── docker-compose.yml
│       └── litellm/config.yaml
├── .env.example
├── package.json
├── pnpm-workspace.yaml
└── turbo.json
```

### Frontend (`apps/web`)
- **Framework:** Next.js 15 (`--turbopack`), React 19, TypeScript, Tailwind CSS v4, Zustand
- **UI & Visualization:** React Three Fiber / Three.js (`brain-scene`), React Flow (`@xyflow/react`), Recharts, Framer Motion, `cmdk` command palette, Lucide icons
- **Developer Tools:** Monaco Editor, xterm.js (`@xterm/xterm`)
- **Dashboard Views:** `home`, `chat`, `agents`, `models`, `memory`, `knowledge`, `projects`, `editor`, `terminal`, `automations`, `mcp`, `notes`, `search`, `dashboards`, `settings`

### Backend (`apps/api`)
- **Framework:** FastAPI (`0.1.0`), Uvicorn, Pydantic Settings
- **AI & Orchestration:** LiteLLM, LangGraph, LangChain, OpenAI & Anthropic SDKs, Sentence Transformers, Celery
- **Data & Memory:** SQLAlchemy (asyncpg) + Alembic, Redis, Neo4j, Qdrant
- **API Routers (`/api/v1`):** `chat`, `models`, `agents`, `memory`, `knowledge`, `projects`, `terminal`, `automations`, `mcp`, `notes`, `search`, `dashboards`, `settings`
- **Docs & Health:** `/api/docs`, `/api/redoc`, `/health`

### Infrastructure (`infrastructure/docker`)
`docker-compose.yml` provisions the local development backing services:
- **PostgreSQL 16** (`5432`)
- **Redis 7** (`6379`)
- **Neo4j 5 Community** with APOC (`7474`, `7687`)
- **Qdrant** (`6333`, `6334`)
- **RabbitMQ 3** with Management UI (`5672`, `15672`)
- **LiteLLM Proxy** (`4000`) configured via `infrastructure/docker/litellm/config.yaml`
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

   Update `.env` with your API keys (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`) and secret values as needed.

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
     uvicorn app.main:app --reload --port 8000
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
