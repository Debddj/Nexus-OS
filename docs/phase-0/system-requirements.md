# Nexus OS — System Requirements (Phase 0)

This document formally specifies the capabilities Nexus OS must support across all 11 core categories. Each subsystem feature defines its behavior, owning component, dependencies, inputs, outputs, failure modes, and required permissions.

---

## 1. Intelligence

### 1.1 Intent Understanding & Central Reasoning
- **What it does:** Interprets user goals, decomposes complex requests, selects appropriate models/agents, and decides whether to respond directly or delegate to a workflow/agent.
- **Implemented by:** `apps/worker/orchestration` (Central Intelligence) + `packages/provider_adapters`
- **Depends on:** `packages/model_registry`, `packages/memory`, `packages/agent_registry`, `apps/api/auth`
- **Receives:** Structured `AgentTaskRequest` (`packages/contracts`), conversation history, retrieved memory context, active workspace ID.
- **Produces:** Structured `AgentTaskResult`, execution plan (`WorkflowPlan`), or direct streaming response tokens.
- **Failure behavior:** Falls back to secondary configured model via LiteLLM; if all models fail, returns a structured `ErrorEnvelope` (`MODEL_UNAVAILABLE`) with retry guidance.
- **Permissions required:** `intelligence:reason`, `model:invoke`.

### 1.2 Planning & Task Delegation
- **What it does:** Breaks multi-step goals into dependency-ordered subtasks and assigns each step to specialized agents or tools.
- **Implemented by:** `apps/worker/graphs` (LangGraph planner graph) + `apps/worker/orchestration`
- **Depends on:** `packages/contracts`, `packages/agent_registry`, `apps/api/database`
- **Receives:** High-level user objective, workspace constraints, available tool/agent catalog.
- **Produces:** Directed task graph (DAG) with typed `SubtaskSpec` nodes and persisted task states.
- **Failure behavior:** Marks failed node, retries idempotent steps up to configured limit, or pauses and escalates to user approval.
- **Permissions required:** `task:create`, `agent:delegate`.

---

## 2. Agents

### 2.1 Specialized Agent Execution
- **What it does:** Runs domain-specific agents (`ceo`, `planner`, `coder`, `researcher`, `debugger`, `reviewer`, `terminal-agent`) with scoped system prompts, tools, and model bindings.
- **Implemented by:** `apps/worker/agents` + `packages/agent_registry`
- **Depends on:** `packages/contracts`, `packages/tools`, `packages/model_registry`, `packages/sandbox`
- **Receives:** `AgentTaskRequest` (task ID, agent ID, structured context, permission scope).
- **Produces:** Structured `AgentTaskResult` (status, artifacts, tool call trace, token/cost metrics).
- **Failure behavior:** Captures structured error, emits `agent.status` (`failed`) event over WebSocket, and preserves partial execution logs.
- **Permissions required:** `agent:execute:<agent_id>` plus tool-specific permissions.

### 2.2 Parallel Execution & Multi-Agent Collaboration
- **What it does:** Executes independent subtasks concurrently across worker processes and coordinates handoffs via shared state and contracts.
- **Implemented by:** `apps/worker/orchestration` + Celery/RabbitMQ + `apps/worker/graphs`
- **Depends on:** RabbitMQ broker, Redis state store, `packages/contracts`
- **Receives:** Parallel execution graph branches and shared workspace context.
- **Produces:** Aggregated branch outputs merged into parent workflow state.
- **Failure behavior:** Isolates branch failure; cancels or compensates dependent branches while reporting unaffected outputs.
- **Permissions required:** `agent:delegate`, `workflow:execute`.

---

## 3. Software Factory

### 3.1 Code Generation, Editing & Refactoring
- **What it does:** Reads, creates, and modifies project source files inside scoped workspace directories.
- **Implemented by:** `apps/worker/agents` (`coder`) + `packages/tools` (file/git tools) + `packages/sandbox`
- **Depends on:** `workspaces/projects/`, Permission Manager, `apps/api/routers/projects.py`
- **Receives:** Target project path, coding specification, repository context.
- **Produces:** File diffs, updated source files, and structured change summaries.
- **Failure behavior:** Rejects path traversal outside assigned workspace; rolls back incomplete edits on validation error.
- **Permissions required:** `workspace:read`, `workspace:write`.

### 3.2 Debugging & Automated Testing
- **What it does:** Runs linters, type checks, and test suites inside sandboxed environments, parses failures, and proposes/applies fixes.
- **Implemented by:** `apps/worker/execution` + `apps/worker/agents` (`debugger`, `reviewer`) + `packages/sandbox`
- **Depends on:** `packages/tools`, Docker/sandbox runtime, `packages/evaluations`
- **Receives:** Project workspace path, test command, failure logs/stack traces.
- **Produces:** Structured `ExecutionResult` (exit code, stdout/stderr, parsed test counts, fix patch).
- **Failure behavior:** Enforces execution timeout and memory/CPU caps; terminates runaway processes and reports timeout status.
- **Permissions required:** `sandbox:execute`, `workspace:read`, `workspace:write` (for auto-fix).

---

## 4. Model Management

### 4.1 Unified Local & Cloud Model Registry
- **What it does:** Maintains metadata, capabilities, context limits, pricing, and live availability for cloud (OpenAI, Anthropic) and local (Ollama) models.
- **Implemented by:** `packages/model_registry` + `apps/api/routers/models.py`
- **Depends on:** `infrastructure/litellm/config.yaml`, Ollama service, PostgreSQL
- **Receives:** Model configuration updates, health probe responses.
- **Produces:** Normalized `ModelInfo` catalog and live health status (`online`, `offline`, `degraded`).
- **Failure behavior:** Marks unreachable models `offline` without crashing catalog queries.
- **Permissions required:** `model:read`, `model:configure` (for mutations).

### 4.2 Routing & Fallback
- **What it does:** Routes requests by capability, cost, latency, or privacy policy across LiteLLM and falls back automatically on provider errors or rate limits.
- **Implemented by:** `packages/provider_adapters` + LiteLLM Proxy (`infrastructure/litellm`)
- **Depends on:** `packages/model_registry`, Redis response cache
- **Receives:** `ModelInvocationRequest` (messages, capability constraints, preferred model, fallback policy).
- **Produces:** `ModelInvocationResponse` (content, tool calls, resolved model ID, latency, token cost).
- **Failure behavior:** Retries with exponential backoff, switches to configured fallback model, or raises `ProviderUnavailableError`.
- **Permissions required:** `model:invoke`.

---

## 5. Memory

### 5.1 Personal, Episodic, Semantic & Procedural Memory
- **What it does:** Persists user preferences (personal), timestamped interaction events (episodic), facts/embeddings (semantic), and reusable workflows/skills (procedural).
- **Implemented by:** `packages/memory` + `apps/api/routers/memory.py`
- **Depends on:** PostgreSQL + pgvector (metadata and vector embeddings), Redis (short-term working memory)
- **Receives:** Conversation turns, explicit memory writes, semantic search queries.
- **Produces:** Ranked `MemoryRecord` items with relevance scores and provenance metadata.
- **Failure behavior:** Degrades gracefully to keyword/recency ranking when vector search is unavailable; deterministically backfills embeddings.
- **Permissions required:** `memory:read`, `memory:write`, `memory:delete`.

### 5.2 Project Memory & Knowledge Graph
- **What it does:** Links entities (projects, files, concepts, agents, notes) and their relationships for structured multi-hop retrieval.
- **Implemented by:** `packages/memory` + `apps/api/routers/knowledge.py`
- **Depends on:** Neo4j (`infrastructure/docker`), PostgreSQL
- **Receives:** Extracted entities/relations, Cypher/graph traversal queries.
- **Produces:** Graph subtrees (`nodes`, `edges`) rendered in the Knowledge UI and injected into agent context.
- **Failure behavior:** Returns cached or partial subgraph and logs Neo4j connectivity failure.
- **Permissions required:** `knowledge:read`, `knowledge:write`.

---

## 6. Voice

### 6.1 Speech Recognition (STT) & Speech Synthesis (TTS)
- **What it does:** Streams user microphone audio into transcripts and converts assistant replies into low-latency synthesized speech chunks.
- **Implemented by:** `apps/voice/stt`, `apps/voice/tts`, `apps/voice/agent.py`
- **Depends on:** `apps/voice/sessions`, `packages/provider_adapters`, WebSocket audio transport
- **Receives:** Raw audio frames (`PCM`/`Opus`) and text response streams.
- **Produces:** `TranscriptSegment` events and `SpeechChunk` audio streams.
- **Failure behavior:** Emits voice session degradation event and falls back to text-only chat channel.
- **Permissions required:** `voice:session`, `media:audio`.

### 6.2 Natural Conversation & Interruption (Barge-In)
- **What it does:** Detects user speech during TTS playback, cancels active synthesis/generation cleanly, and pivots to the new user turn.
- **Implemented by:** `apps/voice/interruption` + `apps/voice/sessions`
- **Depends on:** `apps/voice/stt`, `apps/voice/tts`, `apps/worker/orchestration`
- **Receives:** Voice activity detection (VAD) signals and active generation cancellation tokens.
- **Produces:** `InterruptionSignal` and flushed playback state.
- **Failure behavior:** Forces stream reset on timeout and restores session to listening state.
- **Permissions required:** `voice:session`.

---

## 7. Remote Control

### 7.1 Mobile & Tablet Web Access
- **What it does:** Provides responsive dashboard, chat, notifications, and approval controls from mobile/tablet browsers over authenticated API & WebSocket connections.
- **Implemented by:** `apps/web` (`app/`, `components/`, `services/`) + `apps/api/auth`
- **Depends on:** `apps/api/main.py` (REST + `/api/v1/chat/ws`), TLS/reverse proxy (`infrastructure/deployment`)
- **Receives:** Authenticated HTTPS requests and WebSocket subscriptions.
- **Produces:** Real-time UI updates, remote task triggers, and human-in-the-loop approvals.
- **Failure behavior:** Reconnects WebSocket automatically (`NexusWebSocketClient`); rejects unauthenticated remote sessions with HTTP `401`.
- **Permissions required:** `auth:session`, `remote:control`.

---

## 8. Automation

### 8.1 Scheduled & Event-Driven Workflows
- **What it does:** Executes recurring cron jobs and event triggers (file changes, webhooks, system alerts) against agent workflows.
- **Implemented by:** `apps/worker/workflows` + `apps/api/routers/automations.py`
- **Depends on:** Celery beat/workers, RabbitMQ, PostgreSQL, Permission Manager
- **Receives:** Automation definitions (schedule/trigger rule, target workflow ID, parameter payload).
- **Produces:** `automation_runs` audit entries, notifications, and workflow outputs.
- **Failure behavior:** Records run error, applies retry policy, disables repeatedly failing trigger if configured, and notifies user.
- **Permissions required:** `automation:manage`, `workflow:execute`.

---

## 9. Content Generation

### 9.1 Image, Video, Audio Generation & Editing
- **What it does:** Generates and transforms media assets (images, audio, video) and stores outputs in managed storage.
- **Implemented by:** `packages/media` + `packages/provider_adapters`
- **Depends on:** `storage/assets/`, `storage/exports/`, `packages/contracts`, `apps/worker/execution`
- **Receives:** Media generation/edit prompts, source asset references, output format parameters.
- **Produces:** `MediaAsset` metadata records and persisted files in `storage/assets/` or `storage/exports/`.
- **Failure behavior:** Cleans up partial temp files, returns `MEDIA_GENERATION_FAILED` error with provider detail.
- **Permissions required:** `media:generate`, `storage:write`.

---

## 10. Security

### 10.1 Authentication & Permission Management
- **What it does:** Authenticates API/WebSocket callers and enforces least-privilege capability checks before any Control Plane decision dispatches to the Execution Plane.
- **Implemented by:** `apps/api/auth` + Control Plane Permission Manager
- **Depends on:** PostgreSQL (`permission_policies`, `audit_logs`), Redis session store, `NEXUS_SECRET_KEY`
- **Receives:** Caller credentials/tokens, requested action, target resource, agent identity.
- **Produces:** `PermissionDecision` (`allow`, `deny`, `require_approval`) + immutable audit log record.
- **Failure behavior:** Fails closed (denies action) on token validation error, missing policy, or auth store outage.
- **Permissions required:** System-level (`auth:verify`).

### 10.2 Execution Sandboxing
- **What it does:** Isolates terminal commands, code execution, browser automation, and MCP tools inside bounded containers/working directories with resource and network limits.
- **Implemented by:** `packages/sandbox` + `apps/worker/execution`
- **Depends on:** Docker runtime, `workspaces/projects/`, `packages/tools`
- **Receives:** `SandboxPolicy` (timeout, CPU/memory limits, allowed paths, network flag) + command/tool invocation.
- **Produces:** Contained `ExecutionResult` with stdout/stderr and exit code.
- **Failure behavior:** Kills container/process on timeout or OOM, discards ephemeral filesystem changes outside mounted workspace, logs security violation.
- **Permissions required:** `sandbox:execute`, explicit `PermissionDecision(decision="allow")`.

---

## 11. Observability

### 11.1 Execution Logs, Model Usage, Errors & Performance
- **What it does:** Captures structured logs, token counts, USD cost attribution, latency histograms, error traces, and live system health metrics.
- **Implemented by:** `apps/api/routers/dashboards.py`, `apps/api/services/`, `infrastructure/monitoring/`
- **Depends on:** PostgreSQL (`model_usage_logs`, `audit_logs`), Redis, LiteLLM metrics, `apps/web/app/(dashboard)/dashboards`
- **Receives:** Structured telemetry events (`EventEnvelope`) from API, Worker, Voice, and Sandbox components.
- **Produces:** Aggregated dashboard metrics (`/api/v1/dashboards/metrics/summary`, `/usage`), Prometheus/OTel metrics, and error alerts.
- **Failure behavior:** Drops non-critical telemetry on backpressure via bounded buffers rather than blocking user-facing execution; logs warning locally.
- **Permissions required:** `observability:read`.
