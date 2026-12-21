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
- `NEXUS_SECRET_KEY` (generate a unique 32+ character value before any non-development exposure)
- `NEXUS_ADMIN_PASSWORD` or `NEXUS_ADMIN_PASSWORD_HASH`
- `POSTGRES_PASSWORD` and the matching password in `DATABASE_URL`
- Optional `NEXUS_ALLOWED_ORIGINS` (comma-separated extra browser origins)
- Optional `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` if not using local Ollama models
- Port overrides if `5432`, `6379`, `4000`, `11434`, `8000`, or `3000` conflict on your host.

Development placeholders are rejected when `NEXUS_ENV` is set to `production` or any other non-development/test value.

---

## 2. Start Backing Infrastructure

From the repository root:

```bash
pnpm docker:up
```

This starts PostgreSQL 16, Redis 7, and LiteLLM Proxy (`infrastructure/litellm/config.yaml`) from `infrastructure/docker/docker-compose.yml`. Ollama is optional and starts with `pnpm docker:up:local`.

PostgreSQL mounts `infrastructure/database/schema.sql` into its init directory, so a fresh `nexus_postgres_data` volume is initialized automatically. If you have an existing volume created before that mount was added, apply the baseline schema once:

```bash
docker compose -f infrastructure/docker/docker-compose.yml exec -T postgres \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < infrastructure/database/schema.sql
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
