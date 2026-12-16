# Nexus OS — Development Standards & Conventions (Phase 0)

All contributors and subsystems must follow these conventions to keep the monorepo consistent and interoperable.

---

## 1. Python Coding Conventions
- **Runtime:** Python `>= 3.11`.
- **Formatting & Linting:** `ruff` (`line-length = 100`, `target-version = "py311"`).
- **Static Typing:** All public functions, methods, and return values require type annotations (`mypy`-compatible).
- **Validation:** Use **Pydantic v2** (`BaseModel`, `Field`, `ConfigDict`) for API schemas, agent inputs/outputs, tool contracts, and `pydantic-settings` for configuration. Never pass untyped free-form dicts across subsystem boundaries when a contract exists in `packages/contracts`.
- **Async I/O:** FastAPI endpoints, database queries (`asyncpg`), HTTP calls (`httpx`), and queue consumers must be `async` unless wrapping blocking CPU/subprocess work in an executor.

## 2. TypeScript Coding Conventions
- **Compiler:** Strict TypeScript (`"strict": true`, `noEmit: true`).
- **Path Aliases:** Use `@/*` (mapped to `apps/web/*`) rather than deep relative imports (`../../../`).
- **Framework:** Next.js App Router (`apps/web/app`), React 19 functional components, Tailwind CSS v4, Zustand stores (`apps/web/stores`).
- **Layering:**
  - `app/` — Route pages and layouts only.
  - `components/` — Reusable presentational and UI shell components.
  - `features/` — Domain feature slices (`chat`, `agents`, `models`, `memory`, `knowledge`).
  - `hooks/` — Custom React hooks (`use-websocket.ts`).
  - `services/` — Typed REST (`api.ts`) and WebSocket (`websocket.ts`) transport clients.

## 3. API Request and Response Schemas
- **Prefix & Versioning:** All REST and WebSocket endpoints live under `/api/v1/<resource>` (plus `/health`, `/api/docs`, `/api/redoc`).
- **Schemas:** Request/response models live in `apps/api/schemas/` or `packages/contracts/` and inherit from `pydantic.BaseModel`.
- **Naming:** JSON fields use `snake_case` in Python API payloads; TypeScript clients map or type them explicitly.
- **Standard Error Envelope:** Errors return HTTP status codes (`400`, `401`, `403`, `404`, `422`, `500`, `503`) with:
  ```json
  {
    "error": {
      "code": "PERMISSION_DENIED",
      "message": "Human-readable summary",
      "trace_id": "uuid",
      "details": {}
    }
  }
  ```

## 4. Database Naming Conventions
- **PostgreSQL:**
  - Tables: plural `snake_case` (e.g., `agent_executions`, `model_usage_logs`, `permission_policies`).
  - Primary keys: `id UUID PRIMARY KEY DEFAULT gen_random_uuid()` (or stable slug `TEXT` for registry lookup tables where appropriate).
  - Foreign keys: `<singular_table>_id` (e.g., `workspace_id`, `project_id`, `conversation_id`).
  - Timestamps: `created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()`, `updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()`.
  - Indexes: `idx_<table>_<column(s)>`.
- **Qdrant:** Collection names prefixed with `nexus_` in `snake_case` (`nexus_memories`, `nexus_documents`, `nexus_code`).
- **Neo4j:** Node labels in `PascalCase` (`Project`, `Concept`, `Agent`, `File`), relationship types in `UPPER_SNAKE_CASE` (`BELONGS_TO`, `DEPENDS_ON`, `REFERENCES`).
- **Redis:** Colon-delimited namespaces `nexus:<subsystem>:<entity>:<id>` (e.g., `nexus:ws:session:<id>`, `nexus:litellm:cache:<hash>`).

## 5. Agent Identifiers
- **Format:** Lowercase kebab-case slug matching `^[a-z][a-z0-9-]{1,62}$`.
- **Canonical Core IDs:** `ceo`, `planner`, `coder`, `researcher`, `debugger`, `reviewer`, `terminal-agent`, `voice-agent`.
- **Execution Run IDs:** UUIDv4 string (`execution_id`) generated per invocation.

## 6. Workflow Identifiers
- **Definition IDs:** Prefixed slug `wf-<domain>-<name>` matching `^wf-[a-z0-9-]+$` (e.g., `wf-factory-build-app`, `wf-memory-consolidate`).
- **Run IDs:** UUIDv4 string (`run_id`) stored in `automation_runs` / orchestration state.

## 7. Logging
- **Format:** Structured JSON logs in production; human-readable key-value output in local dev.
- **Required Fields:** `timestamp` (UTC ISO-8601), `level`, `service` (`api`, `worker`, `voice`, `web`), `event`, `trace_id`, and optional `agent_id`, `workflow_id`, `user_id`.
- **Secret Hygiene:** Never log API keys, JWTs, passwords, or raw `.env` values.

## 8. Error Handling
- **Control vs. Execution:** Execution Plane failures return structured `ExecutionResult(success=False, exit_code=..., stderr=...)` or `ToolInvocationResult` rather than crashing the worker process.
- **Fail-Closed Security:** Auth and permission checks always fail closed (`deny`).
- **Exception Wrapping:** Catch external provider/DB exceptions at adapter boundaries and map them to typed domain errors (`ProviderUnavailableError`, `SandboxTimeoutError`, `PermissionDeniedError`).

## 9. Environment Variables
- **Naming:** `UPPER_SNAKE_CASE` grouped by subsystem.
- **Source of Truth:** `.env.example` documents every supported variable with safe local defaults or placeholders.
- **Loading:** Loaded via `apps/api/config.py` (`pydantic_settings.BaseSettings`); never hardcode secrets in code or Dockerfiles.
- **Frontend Exposure:** Only browser-safe variables may use the `NEXT_PUBLIC_` prefix.

## 10. Testing Standards
- **Python (`tests/`):** `pytest` + `fastapi.testclient.TestClient` for API contracts, unit tests for `packages/*`, `apps/worker`, and `apps/voice`.
- **Frontend (`apps/web`):** `tsc --noEmit` (`pnpm type-check`), `eslint` (`pnpm lint`), and `next build` (`pnpm build`).
- **Pre-Merge Gate:** Every feature branch must pass `pytest`, `pnpm type-check`, and `pnpm lint` before merging into `develop`.
