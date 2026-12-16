# Nexus OS — Development Environment Guide (Phase 0)

## Prerequisites

- **Node.js** `>= 20.0.0`
- **pnpm** `9.15.0`
- **Python** `>= 3.11`
- **Docker** & **Docker Compose**
- **Git**

---

## 1. Environment Configuration

Copy `.env.example` to `.env` in the repository root:

```bash
cp .env.example .env
```

Review and update:
- `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` (optional if using local Ollama models)
- `NEXUS_SECRET_KEY` (replace default placeholder before non-local exposure)
- Port overrides if `5432`, `6379`, `7474`, `7687`, `6333`, `5672`, `15672`, `4000`, `11434`, `8000`, or `3000` conflict on your host.

---

## 2. Start Backing Infrastructure

From the repository root:

```bash
pnpm docker:up
```

This starts PostgreSQL 16, Redis 7, Neo4j 5, Qdrant, RabbitMQ 3, LiteLLM Proxy (`infrastructure/litellm/config.yaml`), and Ollama from `infrastructure/docker/docker-compose.yml`.

To apply the Phase 0 baseline relational schema to PostgreSQL:

```bash
psql "postgresql://nexus:nexus_dev_password@localhost:5432/nexus_os" -f infrastructure/database/schema.sql
```

Inspect logs or stop services:

```bash
pnpm docker:logs
pnpm docker:down
```

---

## 3. Install Application Dependencies

### Frontend (`apps/web`)
```bash
pnpm install
```

### Python Apps & Shared Packages
Create a virtual environment and install `apps/api`, `apps/worker`, `apps/voice`, and `packages/*`:

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux:        source .venv/bin/activate

pip install -e "./apps/api[dev]"
pip install -e "./packages/contracts"
```

---

## 4. Run Local Services

| Service | Command | Endpoint |
| --- | --- | --- |
| **Web (`apps/web`)** | `pnpm dev` | `http://localhost:3000` |
| **API (`apps/api`)** | `cd apps/api && uvicorn main:app --reload --port 8000` | `http://localhost:8000/api/docs` |
| **Health Check** | `curl http://localhost:8000/health` | `200 OK` |

---

## 5. Verification Commands

Run before committing or opening a pull request:

```bash
# Python tests
python -m pytest -v tests

# Frontend type-check, lint, and production build
pnpm type-check
pnpm lint
pnpm build
```
