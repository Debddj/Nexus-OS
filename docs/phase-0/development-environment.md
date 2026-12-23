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

---

## 6. Production Deployment Notes

`infrastructure/docker/docker-compose.prod.yml` provisions **backing services only**
(PostgreSQL 16, Redis 7, LiteLLM Proxy, and optional Ollama). It does not build or run
the FastAPI API or the Next.js web app; there are no production app container images yet.
Run those two processes on the host (or in your own orchestrator) and put a TLS-terminating
reverse proxy in front of them.

### Required production configuration

Use a real production `.env` (never reuse `.env.example` placeholders). When `NEXUS_ENV` is
not a development/test value, the API refuses to start with weak or default secrets.

- `NEXUS_ENV=production`
- `NEXUS_SECRET_KEY`: unique random value of 32+ characters
- `NEXUS_ADMIN_PASSWORD` (12+ non-placeholder characters) or `NEXUS_ADMIN_PASSWORD_HASH`
  (precomputed Argon2id hash)
- `POSTGRES_USER`, `POSTGRES_PASSWORD` (12+ characters), `POSTGRES_DB`, and a matching
  `DATABASE_URL` (percent-encode special characters in the URL password)
- `LITELLM_MASTER_KEY` (16+ non-placeholder characters), `LITELLM_BASE_URL=http://localhost:4000`,
  and optional provider keys
- `REDIS_URL=redis://localhost:6379/0` when using the host override below
- `NEXUS_ALLOWED_ORIGINS` set to the deployed frontend origin(s) when it differs from
  `http://localhost:3000`, and `SESSION_COOKIE_SECURE=true` behind HTTPS
- `NEXT_PUBLIC_API_URL` for the browser-facing API URL, set before building the frontend

### Start production backing services

For host-launched API/web processes, include the loopback override so the API can reach
PostgreSQL and Redis without exposing them publicly:

```bash
docker compose -f infrastructure/docker/docker-compose.prod.yml \
  -f infrastructure/docker/docker-compose.prod-host.yml up -d
```

The base `docker-compose.prod.yml` alone publishes no Postgres/Redis/Ollama ports; LiteLLM is
always bound to `127.0.0.1:${LITELLM_PORT:-4000}`. Never expose the backing-service ports on a
public interface.

A fresh Compose volume is initialized from `infrastructure/database/schema.sql`. Use one
initialization path per database: for an empty PostgreSQL database not initialized from
`schema.sql`, run migrations before starting the API:

```bash
python -m alembic -c apps/api/alembic.ini upgrade head
```

Do not run Alembic `upgrade` against a `schema.sql`-initialized database: `schema.sql` is a
full baseline snapshot and does not create or stamp `alembic_version`.

### Build and launch the applications

Install backend and frontend dependencies as described in sections 3 and 4, with production
environment values loaded. Ensure `NEXT_PUBLIC_API_URL` is set before building the web app
(for example, `/api/v1` when reverse-proxying the API on the same origin).

```bash
# Build the frontend for production (from the repository root)
pnpm --dir apps/web build
```

Run the two processes under your process supervisor:

```bash
# API (from apps/api)
uvicorn main:app --host 127.0.0.1 --port 8000

# Web (from the repository root)
pnpm --dir apps/web start
```

Configure the reverse proxy for TLS and WebSocket upgrades on `/api/v1/chat/ws`,
`/api/v1/events/ws`, and `/api/v1/terminal/ws/`. Terminal sessions require the API host to
have the Docker CLI/daemon and the configured `SANDBOX_DEFAULT_IMAGE` available, with
`NEXUS_WORKSPACES_ROOT` on persistent storage.
