# Nexus OS — System Architecture & Plane Boundaries (Phase 0)

## Architectural Principle

Nexus OS enforces a strict separation between **deciding what should happen** (**Control Plane**) and **performing side-effectful operations** (**Execution Plane**).

An AI agent never receives unrestricted host access. Every tool call, shell command, file mutation, browser action, or external integration must be authorized by the Control Plane before the Execution Plane runs it inside a scoped, observable environment.

```mermaid
flowchart TB
    User["User (Web UI / Mobile / Voice)"] --> Gateway["API Gateway (apps/api)"]

    subgraph CP["Control Plane (Decision & Governance)"]
        Gateway --> Auth["Permission Manager (apps/api/auth)"]
        Gateway --> Intel["Central Intelligence"]
        Intel --> Orchestrator["Workflow Orchestrator (apps/worker/orchestration)"]
        Intel --> MemoryMgr["Memory Manager (packages/memory)"]
        Orchestrator --> AgentReg["Agent Registry (packages/agent_registry)"]
        Orchestrator --> ModelReg["Model Registry (packages/model_registry)"]
        Orchestrator --> TaskMgr["Task Manager (apps/api/database)"]
    end

    Auth -->|"PermissionDecision (allow / deny / approve)"| Gate{"Execution Gate"}
    Orchestrator -->|"Typed Tool / Sandbox Request"| Gate

    subgraph EP["Execution Plane (Controlled Runtime)"]
        Gate --> Sandbox["Sandbox & Coding Env (packages/sandbox)"]
        Gate --> Terminal["Terminal Execution (apps/worker/execution)"]
        Gate --> FileGit["File & Git Ops (workspaces/projects)"]
        Gate --> Browser["Browser Automation"]
        Gate --> MCP["MCP Tool Runner (packages/mcp)"]
        Gate --> Media["Media Generation (packages/media)"]
        Gate --> TestEnv["Testing Environments (tests / sandbox)"]
    end

    subgraph Data["Backing Infrastructure"]
        PG["PostgreSQL (State & Audit)"]
        Redis["Redis (Cache & PubSub)"]
        Qdrant["Qdrant (Vectors)"]
        Neo4j["Neo4j (Knowledge Graph)"]
        Rabbit["RabbitMQ (Task Queue)"]
        LiteLLM["LiteLLM + Ollama"]
    end

    CP --> Data
    EP -->|"Structured Results & Telemetry"| CP
```

---

## A. Control Plane

Responsible for reasoning, routing, policy enforcement, state persistence, and orchestration.

| Component | Responsibility | Primary Location |
| --- | --- | --- |
| **API Gateway** | HTTP/REST & WebSocket ingress, request validation, rate limiting, CORS | `apps/api/main.py`, `apps/api/routers/` |
| **Permission Manager** | Caller auth, capability checks, human-in-the-loop approval gates, audit logging | `apps/api/auth/`, `packages/contracts/` |
| **Central Intelligence** | Intent parsing, task decomposition, reflection, response synthesis | `apps/worker/orchestration/`, `apps/worker/graphs/` |
| **Agent Registry** | Versioned catalog of agent roles, allowed tools, default models | `packages/agent_registry/` |
| **Model Registry** | Cloud & local LLM metadata, health checks, routing/fallback policies | `packages/model_registry/`, `packages/provider_adapters/` |
| **Workflow Orchestrator** | Multi-step DAG & LangGraph state transitions, retries, parallel branches | `apps/worker/workflows/`, `apps/worker/graphs/` |
| **Memory Manager** | Episodic, semantic, procedural, personal, and knowledge-graph retrieval | `packages/memory/` |
| **Task Manager** | Durable task state, queue dispatch, cancellation, status streaming | `apps/api/services/`, `apps/worker/orchestration/` |

### Control Plane Guarantees
1. **No direct OS execution:** Control Plane services never execute arbitrary shell commands or unvalidated filesystem paths.
2. **Typed contracts:** Cross-component messages use Pydantic v2 models defined in `packages/contracts`.
3. **Fail-closed authorization:** Missing or ambiguous permissions default to `deny` or `require_approval`.

---

## B. Execution Plane

Responsible for executing approved actions inside isolated, resource-bounded environments.

| Component | Responsibility | Primary Location |
| --- | --- | --- |
| **Coding Environments** | Scoped file editing, AST inspection, dependency management inside project roots | `workspaces/projects/`, `packages/tools/` |
| **Terminal Execution** | Sandboxed shell execution with timeout, CPU/RAM limits, and allowlisted dirs | `apps/worker/execution/`, `packages/sandbox/` |
| **Browser Automation** | Headless browser navigation, DOM inspection, and form interaction in isolated contexts | `packages/tools/`, `packages/sandbox/` |
| **File Operations** | Path-jailed read/write/export operations across `workspaces/` and `storage/` | `packages/tools/`, `storage/` |
| **Git Operations** | Branching, diffing, committing, and status inspection within project repositories | `packages/tools/` |
| **MCP Tool Execution** | External tool invocation through pinned, policy-checked MCP server adapters | `packages/mcp/` |
| **Media Generation** | Image, audio, and video generation/transcoding pipelines | `packages/media/` |
| **Testing Environments** | Isolated test runners (`pytest`, `tsc`, project test suites) returning structured results | `apps/worker/execution/`, `packages/evaluations/` |

### Execution Plane Guarantees
1. **Path jailing:** File and Git tools resolve canonical paths and reject traversal outside the assigned `workspaces/projects/<project>` or `storage/` root.
2. **Ephemeral sandboxing:** Untrusted code and terminal commands run inside `packages/sandbox` containers/processes with explicit timeouts and configurable network isolation (`network_enabled=False` by default).
3. **Structured reporting:** Every execution returns a typed `ExecutionResult` (`success`, `exit_code`, `stdout`, `stderr`, `artifacts`, `duration_ms`) back to the Control Plane for auditing and UI streaming.

---

## Request Lifecycle (Control -> Execution -> Observability)

1. **Ingress:** User submits a request from `apps/web` or `apps/voice` to `apps/api`.
2. **Validation & Auth:** `apps/api` validates the payload with Pydantic schemas and resolves identity/permissions via `apps/api/auth`.
3. **Planning:** Central Intelligence (`apps/worker/orchestration`) queries `packages/memory` and `packages/agent_registry`, producing a task plan.
4. **Gatekeeping:** Before any tool or shell action runs, the Permission Manager evaluates a `PermissionCheckRequest` and returns a `PermissionDecision`.
5. **Execution:** Approved actions are dispatched to `apps/worker/execution` inside `packages/sandbox` with a `SandboxPolicy`.
6. **Telemetry & Persistence:** Outcomes, token usage, and audit records are persisted in PostgreSQL/Qdrant/Neo4j and streamed to `apps/web` via WebSocket.
