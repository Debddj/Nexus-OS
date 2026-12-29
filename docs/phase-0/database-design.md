# Nexus OS — Initial Database Design (Phase 0)

Nexus OS uses a polyglot persistence layout matching each subsystem's access pattern:

| Store | Role | Source of Truth |
| --- | --- | --- |
| **PostgreSQL 16 + pgvector** | System of record for workspaces, tasks, conversations, agent runs, model usage, policies, audit logs, and Phase 7 memories with vector embeddings | [schema.sql](file:///c:/Users/debnil/projects/Nexus%20OS/infrastructure/database/schema.sql) |
| **Qdrant** | Optional semantic vector search for future ingested documents and code chunks (memory search uses pgvector) | Collections `nexus_memories`, `nexus_documents`, `nexus_code` |
| **Neo4j 5 (APOC)** | Multi-hop knowledge graph linking projects, concepts, files, agents, notes, and tasks | Labels `Workspace`, `Project`, `Concept`, `File`, `Agent`, `Note`, `Task` |
| **Redis 7** | Short-term working memory, WebSocket pub/sub channels, LiteLLM response cache, Celery result backend | Prefix `nexus:<subsystem>:<entity>:<id>` |

---

## 1. Relational Schema (PostgreSQL)

The full DDL is defined in [schema.sql](file:///c:/Users/debnil/projects/Nexus%20OS/infrastructure/database/schema.sql):

- **Core Organization:** `workspaces`, `projects`, `tasks` (supports hierarchical `parent_task_id` and JSONB input/output contracts).
- **Dialogue:** `conversations`, `messages` (stores tool calls, tool results, token usage, latency).
- **Orchestration & Models:** `agents`, `agent_executions`, `models`, `model_usage_logs`.
- **Memory & Knowledge:** `memories` (`personal`, `episodic`, `semantic`, `procedural`, `project`, plus legacy aliases), `memory_embeddings` (JSON vectors with a PostgreSQL `vector(256)` column and HNSW index), `memory_sources`, `memory_relationships`, `memory_access_logs`, `notes`.
- **Automation & Integrations:** `automations`, `automation_runs`, `mcp_servers`.
- **Security & Governance:** `permission_policies` (`allow`, `deny`, `require_approval`), `audit_logs`.

## 2. Vector Collections (Qdrant)

| Collection | Payload Key Fields | Purpose |
| --- | --- | --- |
| `nexus_memories` | `memory_id`, `workspace_id`, `memory_type`, `importance`, `tags` | Semantic & episodic memory recall |
| `nexus_documents` | `document_id`, `workspace_id`, `source_path`, `chunk_index` | Grounded document RAG |
| `nexus_code` | `project_id`, `file_path`, `symbol_name`, `language` | Codebase semantic retrieval |

## 3. Knowledge Graph (Neo4j)

- **Node Labels:** `Workspace`, `Project`, `Concept`, `Person`, `Agent`, `Model`, `Note`, `Task`, `File`, `Memory`
- **Relationships:** `BELONGS_TO`, `DEPENDS_ON`, `CREATED_BY`, `REFERENCES`, `RELATED_TO`, `EXECUTED_BY`

## 4. Cache & Messaging Keys (Redis)

- `nexus:litellm:cache:<hash>` — Cached LLM completions
- `nexus:ws:events:<workspace_id>` — Real-time pub/sub event channel
- `nexus:voice:session:<session_id>` — Active voice session & barge-in state
- `nexus:rate_limit:<actor_id>` — API gateway rate-limiting counters

