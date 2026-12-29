-- ============================================================================
-- NEXUS OS — Relational Schema (PostgreSQL 16)
-- Phase 1 Core Schema (13 Tables)
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS vector;

-- ── 1. Users & Sessions ────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) NOT NULL UNIQUE,
    username VARCHAR(128) NOT NULL UNIQUE,
    display_name VARCHAR(255) NOT NULL DEFAULT 'Nexus Admin',
    password_hash TEXT NOT NULL,
    role VARCHAR(64) NOT NULL DEFAULT 'owner',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    is_superuser BOOLEAN NOT NULL DEFAULT TRUE,
    last_login_at TIMESTAMPTZ,
    preferences JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(64) NOT NULL DEFAULT 'active',
    scope VARCHAR(64) NOT NULL DEFAULT 'system',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_users_email ON users(email);
CREATE INDEX IF NOT EXISTS ix_users_status ON users(status);

CREATE TABLE IF NOT EXISTS sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash VARCHAR(255) NOT NULL UNIQUE,
    ip_address VARCHAR(64),
    user_agent TEXT,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ,
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(64) NOT NULL DEFAULT 'active',
    scope VARCHAR(64) NOT NULL DEFAULT 'user',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_sessions_user_id ON sessions(user_id);
CREATE INDEX IF NOT EXISTS ix_sessions_token_hash ON sessions(token_hash);
CREATE INDEX IF NOT EXISTS ix_sessions_expires_at ON sessions(expires_at);
CREATE INDEX IF NOT EXISTS ix_sessions_status ON sessions(status);

-- ── 2. Agents ──────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS agents (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    slug VARCHAR(128) NOT NULL UNIQUE,
    name VARCHAR(255) NOT NULL,
    role VARCHAR(128) NOT NULL DEFAULT 'specialist',
    description TEXT NOT NULL DEFAULT '',
    default_model_id VARCHAR(128) NOT NULL DEFAULT 'claude-sonnet-4',
    allowed_tools JSONB NOT NULL DEFAULT '[]'::jsonb,
    system_prompt TEXT NOT NULL DEFAULT '',
    config JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    status VARCHAR(64) NOT NULL DEFAULT 'idle',
    scope VARCHAR(64) NOT NULL DEFAULT 'system',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_agents_owner_id ON agents(owner_id);
CREATE INDEX IF NOT EXISTS ix_agents_slug ON agents(slug);
CREATE INDEX IF NOT EXISTS ix_agents_status ON agents(status);

-- ── 3. Projects ────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS projects (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE CASCADE,
    name VARCHAR(255) NOT NULL,
    slug VARCHAR(128) NOT NULL UNIQUE,
    description TEXT,
    root_path TEXT,
    repository_url TEXT,
    settings JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(64) NOT NULL DEFAULT 'active',
    scope VARCHAR(64) NOT NULL DEFAULT 'workspace',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_projects_owner_id ON projects(owner_id);
CREATE INDEX IF NOT EXISTS ix_projects_slug ON projects(slug);
CREATE INDEX IF NOT EXISTS ix_projects_status ON projects(status);

-- ── 4. Conversations & Messages ────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS conversations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE CASCADE,
    project_id UUID REFERENCES projects(id) ON DELETE SET NULL,
    title VARCHAR(255) NOT NULL DEFAULT 'New Conversation',
    default_model_id VARCHAR(128),
    default_agent_id UUID REFERENCES agents(id) ON DELETE SET NULL,
    summary TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(64) NOT NULL DEFAULT 'active',
    scope VARCHAR(64) NOT NULL DEFAULT 'personal',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_conversations_owner_id ON conversations(owner_id);
CREATE INDEX IF NOT EXISTS ix_conversations_project_id ON conversations(project_id);
CREATE INDEX IF NOT EXISTS ix_conversations_status ON conversations(status);

CREATE TABLE IF NOT EXISTS messages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    conversation_id UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    agent_id UUID REFERENCES agents(id) ON DELETE SET NULL,
    role VARCHAR(32) NOT NULL,
    content TEXT NOT NULL,
    model_id VARCHAR(128),
    tool_calls JSONB,
    tool_results JSONB,
    token_usage JSONB,
    latency_ms INTEGER,
    status VARCHAR(64) NOT NULL DEFAULT 'completed',
    scope VARCHAR(64) NOT NULL DEFAULT 'conversation',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_messages_conversation_id ON messages(conversation_id);
CREATE INDEX IF NOT EXISTS ix_messages_user_id ON messages(user_id);
CREATE INDEX IF NOT EXISTS ix_messages_status ON messages(status);
CREATE INDEX IF NOT EXISTS ix_messages_conversation_created ON messages(conversation_id, created_at);

-- ── 5. Tasks & Task Dependencies ───────────────────────────────────────────
CREATE TABLE IF NOT EXISTS tasks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    project_id UUID REFERENCES projects(id) ON DELETE SET NULL,
    conversation_id UUID REFERENCES conversations(id) ON DELETE SET NULL,
    assigned_agent_id UUID REFERENCES agents(id) ON DELETE SET NULL,
    parent_task_id UUID REFERENCES tasks(id) ON DELETE SET NULL,
    title VARCHAR(255) NOT NULL,
    description TEXT,
    priority INTEGER NOT NULL DEFAULT 100,
    input_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    output_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(64) NOT NULL DEFAULT 'queued',
    scope VARCHAR(64) NOT NULL DEFAULT 'project',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_tasks_owner_id ON tasks(owner_id);
CREATE INDEX IF NOT EXISTS ix_tasks_project_id ON tasks(project_id);
CREATE INDEX IF NOT EXISTS ix_tasks_conversation_id ON tasks(conversation_id);
CREATE INDEX IF NOT EXISTS ix_tasks_assigned_agent_id ON tasks(assigned_agent_id);
CREATE INDEX IF NOT EXISTS ix_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS ix_tasks_project_status ON tasks(project_id, status);

CREATE TABLE IF NOT EXISTS task_dependencies (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    depends_on_task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    dependency_type VARCHAR(64) NOT NULL DEFAULT 'blocks',
    status VARCHAR(64) NOT NULL DEFAULT 'active',
    scope VARCHAR(64) NOT NULL DEFAULT 'project',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_task_dependencies_pair UNIQUE (task_id, depends_on_task_id)
);

CREATE INDEX IF NOT EXISTS ix_task_dependencies_owner_id ON task_dependencies(owner_id);
CREATE INDEX IF NOT EXISTS ix_task_dependencies_task_id ON task_dependencies(task_id);
CREATE INDEX IF NOT EXISTS ix_task_dependencies_depends_on_task_id ON task_dependencies(depends_on_task_id);
CREATE INDEX IF NOT EXISTS ix_task_dependencies_status ON task_dependencies(status);

-- ── 6. Executions & Agent Runs ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS executions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    task_id UUID REFERENCES tasks(id) ON DELETE SET NULL,
    project_id UUID REFERENCES projects(id) ON DELETE SET NULL,
    execution_type VARCHAR(64) NOT NULL DEFAULT 'workflow',
    input_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    output_payload JSONB,
    error_detail JSONB,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    duration_ms INTEGER,
    status VARCHAR(64) NOT NULL DEFAULT 'queued',
    scope VARCHAR(64) NOT NULL DEFAULT 'workspace',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_executions_owner_id ON executions(owner_id);
CREATE INDEX IF NOT EXISTS ix_executions_task_id ON executions(task_id);
CREATE INDEX IF NOT EXISTS ix_executions_project_id ON executions(project_id);
CREATE INDEX IF NOT EXISTS ix_executions_status ON executions(status);

CREATE TABLE IF NOT EXISTS agent_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    agent_id UUID NOT NULL REFERENCES agents(id) ON DELETE RESTRICT,
    execution_id UUID REFERENCES executions(id) ON DELETE SET NULL,
    task_id UUID REFERENCES tasks(id) ON DELETE SET NULL,
    model_id VARCHAR(128),
    input_contract JSONB NOT NULL DEFAULT '{}'::jsonb,
    output_contract JSONB,
    error_detail JSONB,
    tokens_used INTEGER NOT NULL DEFAULT 0,
    cost_usd NUMERIC(12, 6) NOT NULL DEFAULT 0,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    status VARCHAR(64) NOT NULL DEFAULT 'queued',
    scope VARCHAR(64) NOT NULL DEFAULT 'execution',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_agent_runs_owner_id ON agent_runs(owner_id);
CREATE INDEX IF NOT EXISTS ix_agent_runs_agent_id ON agent_runs(agent_id);
CREATE INDEX IF NOT EXISTS ix_agent_runs_execution_id ON agent_runs(execution_id);
CREATE INDEX IF NOT EXISTS ix_agent_runs_task_id ON agent_runs(task_id);
CREATE INDEX IF NOT EXISTS ix_agent_runs_status ON agent_runs(status);
CREATE INDEX IF NOT EXISTS ix_agent_runs_agent_created ON agent_runs(agent_id, created_at);

-- ── 7. Artifacts ───────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS artifacts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    project_id UUID REFERENCES projects(id) ON DELETE SET NULL,
    task_id UUID REFERENCES tasks(id) ON DELETE SET NULL,
    execution_id UUID REFERENCES executions(id) ON DELETE SET NULL,
    agent_run_id UUID REFERENCES agent_runs(id) ON DELETE SET NULL,
    name VARCHAR(255) NOT NULL,
    artifact_type VARCHAR(64) NOT NULL DEFAULT 'file',
    mime_type VARCHAR(128),
    storage_path TEXT,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    checksum_sha256 VARCHAR(64),
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(64) NOT NULL DEFAULT 'ready',
    scope VARCHAR(64) NOT NULL DEFAULT 'project',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_artifacts_owner_id ON artifacts(owner_id);
CREATE INDEX IF NOT EXISTS ix_artifacts_project_id ON artifacts(project_id);
CREATE INDEX IF NOT EXISTS ix_artifacts_task_id ON artifacts(task_id);
CREATE INDEX IF NOT EXISTS ix_artifacts_execution_id ON artifacts(execution_id);
CREATE INDEX IF NOT EXISTS ix_artifacts_agent_run_id ON artifacts(agent_run_id);
CREATE INDEX IF NOT EXISTS ix_artifacts_status ON artifacts(status);

-- ── 8. Approvals & Audit Logs ──────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS approvals (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    decided_by_id UUID REFERENCES users(id) ON DELETE SET NULL,
    task_id UUID REFERENCES tasks(id) ON DELETE CASCADE,
    agent_run_id UUID REFERENCES agent_runs(id) ON DELETE SET NULL,
    action VARCHAR(128) NOT NULL,
    resource TEXT NOT NULL,
    reason TEXT,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    decision VARCHAR(64),
    decision_note TEXT,
    decided_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    status VARCHAR(64) NOT NULL DEFAULT 'pending',
    scope VARCHAR(64) NOT NULL DEFAULT 'security',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_approvals_owner_id ON approvals(owner_id);
CREATE INDEX IF NOT EXISTS ix_approvals_task_id ON approvals(task_id);
CREATE INDEX IF NOT EXISTS ix_approvals_agent_run_id ON approvals(agent_run_id);
CREATE INDEX IF NOT EXISTS ix_approvals_status ON approvals(status);

CREATE TABLE IF NOT EXISTS audit_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    trace_id VARCHAR(128) NOT NULL,
    actor_id VARCHAR(128) NOT NULL,
    action VARCHAR(128) NOT NULL,
    resource TEXT NOT NULL,
    decision VARCHAR(64) NOT NULL DEFAULT 'allow',
    ip_address VARCHAR(64),
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(64) NOT NULL DEFAULT 'recorded',
    scope VARCHAR(64) NOT NULL DEFAULT 'security',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_audit_logs_user_id ON audit_logs(user_id);
CREATE INDEX IF NOT EXISTS ix_audit_logs_trace_id ON audit_logs(trace_id);
CREATE INDEX IF NOT EXISTS ix_audit_logs_actor_id ON audit_logs(actor_id);
CREATE INDEX IF NOT EXISTS ix_audit_logs_action ON audit_logs(action);
CREATE INDEX IF NOT EXISTS ix_audit_logs_status ON audit_logs(status);
CREATE INDEX IF NOT EXISTS ix_audit_logs_created_at ON audit_logs(created_at);

-- ── 9. Phase 2: Models, Usage Telemetry, Budgets & Benchmarks ──────────────
CREATE TABLE IF NOT EXISTS models (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    model_id VARCHAR(128) NOT NULL UNIQUE,
    provider VARCHAR(64) NOT NULL,
    model_name VARCHAR(255) NOT NULL,
    litellm_model VARCHAR(255) NOT NULL,
    capabilities JSONB NOT NULL DEFAULT '[]'::jsonb,
    context_window INTEGER NOT NULL DEFAULT 128000,
    supports_streaming BOOLEAN NOT NULL DEFAULT TRUE,
    supports_vision BOOLEAN NOT NULL DEFAULT FALSE,
    supports_structured_output BOOLEAN NOT NULL DEFAULT FALSE,
    is_local BOOLEAN NOT NULL DEFAULT FALSE,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    metadata_verified BOOLEAN NOT NULL DEFAULT FALSE,
    cost_per_1k_input NUMERIC(12, 6) NOT NULL DEFAULT 0,
    cost_per_1k_output NUMERIC(12, 6) NOT NULL DEFAULT 0,
    health_status VARCHAR(64) NOT NULL DEFAULT 'unknown',
    avg_latency_ms DOUBLE PRECISION,
    error_count INTEGER NOT NULL DEFAULT 0,
    rate_limit_remaining INTEGER,
    last_checked_at TIMESTAMPTZ,
    last_error TEXT,
    status VARCHAR(64) NOT NULL DEFAULT 'unknown',
    scope VARCHAR(64) NOT NULL DEFAULT 'system',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_models_owner_id ON models(owner_id);
CREATE INDEX IF NOT EXISTS ix_models_model_id ON models(model_id);
CREATE INDEX IF NOT EXISTS ix_models_provider ON models(provider);
CREATE INDEX IF NOT EXISTS ix_models_health_status ON models(health_status);
CREATE INDEX IF NOT EXISTS ix_models_status ON models(status);

CREATE TABLE IF NOT EXISTS model_usage_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    model_id VARCHAR(128) NOT NULL,
    provider VARCHAR(64) NOT NULL DEFAULT 'litellm',
    request_id VARCHAR(128),
    agent_id VARCHAR(128),
    project_id VARCHAR(128),
    workflow_id VARCHAR(128),
    task_id VARCHAR(128),
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd NUMERIC(12, 6) NOT NULL DEFAULT 0,
    latency_ms DOUBLE PRECISION,
    fallback_used BOOLEAN NOT NULL DEFAULT FALSE,
    error_message TEXT,
    status VARCHAR(64) NOT NULL DEFAULT 'success',
    scope VARCHAR(64) NOT NULL DEFAULT 'telemetry',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_model_usage_logs_owner_id ON model_usage_logs(owner_id);
CREATE INDEX IF NOT EXISTS ix_model_usage_logs_model_id ON model_usage_logs(model_id);
CREATE INDEX IF NOT EXISTS ix_model_usage_logs_request_id ON model_usage_logs(request_id);
CREATE INDEX IF NOT EXISTS ix_model_usage_logs_agent_id ON model_usage_logs(agent_id);
CREATE INDEX IF NOT EXISTS ix_model_usage_logs_project_id ON model_usage_logs(project_id);
CREATE INDEX IF NOT EXISTS ix_model_usage_logs_workflow_id ON model_usage_logs(workflow_id);
CREATE INDEX IF NOT EXISTS ix_model_usage_logs_task_id ON model_usage_logs(task_id);
CREATE INDEX IF NOT EXISTS ix_model_usage_logs_status ON model_usage_logs(status);
CREATE INDEX IF NOT EXISTS ix_model_usage_logs_created_at ON model_usage_logs(created_at);
CREATE INDEX IF NOT EXISTS ix_model_usage_logs_model_created ON model_usage_logs(model_id, created_at);

CREATE TABLE IF NOT EXISTS budgets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    scope_type VARCHAR(64) NOT NULL,
    scope_id VARCHAR(128),
    limit_usd NUMERIC(12, 6) NOT NULL DEFAULT 25.000000,
    spent_usd NUMERIC(12, 6) NOT NULL DEFAULT 0,
    period VARCHAR(64) NOT NULL DEFAULT 'daily',
    hard_limit BOOLEAN NOT NULL DEFAULT TRUE,
    period_start TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    status VARCHAR(64) NOT NULL DEFAULT 'active',
    scope VARCHAR(64) NOT NULL DEFAULT 'budget',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_budgets_owner_id ON budgets(owner_id);
CREATE INDEX IF NOT EXISTS ix_budgets_scope_type ON budgets(scope_type);
CREATE INDEX IF NOT EXISTS ix_budgets_scope_id ON budgets(scope_id);
CREATE INDEX IF NOT EXISTS ix_budgets_status ON budgets(status);
CREATE INDEX IF NOT EXISTS ix_budgets_scope_lookup ON budgets(scope_type, scope_id, period);

CREATE TABLE IF NOT EXISTS model_benchmarks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    model_id VARCHAR(128) NOT NULL,
    suite_name VARCHAR(128) NOT NULL DEFAULT 'default',
    category VARCHAR(64) NOT NULL,
    score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    passed_cases INTEGER NOT NULL DEFAULT 0,
    total_cases INTEGER NOT NULL DEFAULT 0,
    avg_latency_ms DOUBLE PRECISION,
    total_cost_usd NUMERIC(12, 6) NOT NULL DEFAULT 0,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(64) NOT NULL DEFAULT 'completed',
    scope VARCHAR(64) NOT NULL DEFAULT 'evaluation',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_model_benchmarks_owner_id ON model_benchmarks(owner_id);
CREATE INDEX IF NOT EXISTS ix_model_benchmarks_model_id ON model_benchmarks(model_id);
CREATE INDEX IF NOT EXISTS ix_model_benchmarks_category ON model_benchmarks(category);
CREATE INDEX IF NOT EXISTS ix_model_benchmarks_status ON model_benchmarks(status);
CREATE INDEX IF NOT EXISTS ix_model_benchmarks_model_category ON model_benchmarks(model_id, category);

-- ── 10. Phase 3: Tool Executions & Permission Policies ─────────────────────
CREATE TABLE IF NOT EXISTS tool_executions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    task_id UUID REFERENCES tasks(id) ON DELETE SET NULL,
    execution_id UUID REFERENCES executions(id) ON DELETE SET NULL,
    project_id UUID REFERENCES projects(id) ON DELETE SET NULL,
    approval_id UUID REFERENCES approvals(id) ON DELETE SET NULL,
    invocation_id VARCHAR(128) NOT NULL UNIQUE,
    agent_id VARCHAR(128) NOT NULL,
    tool_id VARCHAR(128) NOT NULL,
    action VARCHAR(128) NOT NULL,
    sanitized_input JSONB NOT NULL DEFAULT '{}'::jsonb,
    output_summary JSONB,
    output_reference TEXT,
    exit_code INTEGER,
    error_message TEXT,
    permission_level VARCHAR(32) NOT NULL DEFAULT 'read',
    permission_decision VARCHAR(32) NOT NULL DEFAULT 'allow',
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    duration_ms INTEGER,
    status VARCHAR(64) NOT NULL DEFAULT 'completed',
    scope VARCHAR(64) NOT NULL DEFAULT 'execution',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_tool_executions_owner_id ON tool_executions(owner_id);
CREATE INDEX IF NOT EXISTS ix_tool_executions_task_id ON tool_executions(task_id);
CREATE INDEX IF NOT EXISTS ix_tool_executions_execution_id ON tool_executions(execution_id);
CREATE INDEX IF NOT EXISTS ix_tool_executions_project_id ON tool_executions(project_id);
CREATE INDEX IF NOT EXISTS ix_tool_executions_approval_id ON tool_executions(approval_id);
CREATE INDEX IF NOT EXISTS ix_tool_executions_invocation_id ON tool_executions(invocation_id);
CREATE INDEX IF NOT EXISTS ix_tool_executions_agent_id ON tool_executions(agent_id);
CREATE INDEX IF NOT EXISTS ix_tool_executions_tool_id ON tool_executions(tool_id);
CREATE INDEX IF NOT EXISTS ix_tool_executions_status ON tool_executions(status);
CREATE INDEX IF NOT EXISTS ix_tool_executions_created_at ON tool_executions(created_at);
CREATE INDEX IF NOT EXISTS ix_tool_executions_agent_tool ON tool_executions(agent_id, tool_id);

CREATE TABLE IF NOT EXISTS permission_policies (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    actor_pattern VARCHAR(128) NOT NULL,
    tool_id VARCHAR(128) NOT NULL,
    action_pattern VARCHAR(128) NOT NULL DEFAULT '*',
    permission_level VARCHAR(32),
    decision VARCHAR(32) NOT NULL,
    priority INTEGER NOT NULL DEFAULT 100,
    conditions JSONB NOT NULL DEFAULT '{}'::jsonb,
    description TEXT,
    status VARCHAR(64) NOT NULL DEFAULT 'active',
    scope VARCHAR(64) NOT NULL DEFAULT 'security',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_permission_policies_owner_id ON permission_policies(owner_id);
CREATE INDEX IF NOT EXISTS ix_permission_policies_actor_pattern ON permission_policies(actor_pattern);
CREATE INDEX IF NOT EXISTS ix_permission_policies_tool_id ON permission_policies(tool_id);
CREATE INDEX IF NOT EXISTS ix_permission_policies_status ON permission_policies(status);
CREATE INDEX IF NOT EXISTS ix_permission_policies_priority ON permission_policies(priority);

CREATE TABLE IF NOT EXISTS orchestration_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    thread_id VARCHAR(128) NOT NULL UNIQUE,
    request_id VARCHAR(128) NOT NULL,
    conversation_id VARCHAR(128),
    project_id VARCHAR(128),
    source VARCHAR(64) NOT NULL DEFAULT 'chat',
    user_request TEXT NOT NULL,
    intent VARCHAR(64) NOT NULL DEFAULT 'CHAT',
    workflow_type VARCHAR(64) NOT NULL DEFAULT 'conversational',
    active_node VARCHAR(64) NOT NULL DEFAULT 'request_intake',
    current_agent VARCHAR(128),
    delegation_reason TEXT NOT NULL DEFAULT '',
    state_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    approval_required BOOLEAN NOT NULL DEFAULT FALSE,
    approval_status VARCHAR(32) NOT NULL DEFAULT 'not_required',
    approval_id VARCHAR(128),
    clarification_required BOOLEAN NOT NULL DEFAULT FALSE,
    clarification_question TEXT,
    loop_iteration INTEGER NOT NULL DEFAULT 0,
    max_iterations INTEGER NOT NULL DEFAULT 3,
    tokens_used INTEGER NOT NULL DEFAULT 0,
    cost_usd NUMERIC(12, 6) NOT NULL DEFAULT 0,
    error_message TEXT,
    final_response TEXT NOT NULL DEFAULT '',
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    status VARCHAR(64) NOT NULL DEFAULT 'running',
    scope VARCHAR(64) NOT NULL DEFAULT 'orchestration',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_orchestration_runs_owner_id ON orchestration_runs(owner_id);
CREATE INDEX IF NOT EXISTS ix_orchestration_runs_thread_id ON orchestration_runs(thread_id);
CREATE INDEX IF NOT EXISTS ix_orchestration_runs_request_id ON orchestration_runs(request_id);
CREATE INDEX IF NOT EXISTS ix_orchestration_runs_conversation_id ON orchestration_runs(conversation_id);
CREATE INDEX IF NOT EXISTS ix_orchestration_runs_project_id ON orchestration_runs(project_id);
CREATE INDEX IF NOT EXISTS ix_orchestration_runs_intent ON orchestration_runs(intent);
CREATE INDEX IF NOT EXISTS ix_orchestration_runs_status ON orchestration_runs(status);
CREATE INDEX IF NOT EXISTS ix_orchestration_runs_owner_created ON orchestration_runs(owner_id, created_at);

CREATE TABLE IF NOT EXISTS orchestration_checkpoints (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    thread_id VARCHAR(128) NOT NULL,
    checkpoint_id VARCHAR(128) NOT NULL UNIQUE,
    parent_checkpoint_id VARCHAR(128),
    node_name VARCHAR(64) NOT NULL,
    step_number INTEGER NOT NULL DEFAULT 0,
    state_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    interrupt_type VARCHAR(64),
    interrupt_payload JSONB,
    status VARCHAR(64) NOT NULL DEFAULT 'saved',
    scope VARCHAR(64) NOT NULL DEFAULT 'orchestration',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_orchestration_checkpoints_owner_id ON orchestration_checkpoints(owner_id);
CREATE INDEX IF NOT EXISTS ix_orchestration_checkpoints_thread_id ON orchestration_checkpoints(thread_id);
CREATE INDEX IF NOT EXISTS ix_orchestration_checkpoints_checkpoint_id ON orchestration_checkpoints(checkpoint_id);
CREATE INDEX IF NOT EXISTS ix_orchestration_checkpoints_status ON orchestration_checkpoints(status);
CREATE INDEX IF NOT EXISTS ix_orchestration_checkpoints_thread_step ON orchestration_checkpoints(thread_id, step_number);

-- ── Phase 5: Software Factory ────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS factory_runs (
    id UUID PRIMARY KEY,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    run_id VARCHAR(128) NOT NULL UNIQUE,
    project_name VARCHAR(256) NOT NULL,
    request_text TEXT NOT NULL,
    workspace_path TEXT NOT NULL,
    prd_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    architecture_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    tasks_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    test_summary_json JSONB,
    repair_attempts_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    security_report_json JSONB,
    code_review_json JSONB,
    delivery_json JSONB,
    approval_id VARCHAR(128),
    escalation_reason TEXT,
    completed_at TIMESTAMPTZ,
    status VARCHAR(64) NOT NULL DEFAULT 'running',
    scope VARCHAR(64) NOT NULL DEFAULT 'factory',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_factory_runs_owner_id ON factory_runs(owner_id);
CREATE INDEX IF NOT EXISTS ix_factory_runs_run_id ON factory_runs(run_id);
CREATE INDEX IF NOT EXISTS ix_factory_runs_status ON factory_runs(status);
CREATE INDEX IF NOT EXISTS ix_factory_runs_owner_created ON factory_runs(owner_id, created_at);

-- ── Phase 6: Durable Workflows & Visual Automations ──────────────────────────
CREATE TABLE IF NOT EXISTS durable_workflows (
    id UUID PRIMARY KEY,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    execution_id VARCHAR(128) NOT NULL UNIQUE,
    workflow_type VARCHAR(128) NOT NULL,
    category VARCHAR(32) NOT NULL DEFAULT 'long_running',
    current_stage VARCHAR(128) NOT NULL DEFAULT 'init',
    progress_pct DOUBLE PRECISION NOT NULL DEFAULT 0,
    checkpoint_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    pending_actions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    completed_actions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    failures_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    stage_attempts_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    pause_reason TEXT,
    approval_id VARCHAR(128),
    backend VARCHAR(32) NOT NULL DEFAULT 'durable_db',
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    started_at TIMESTAMPTZ,
    status VARCHAR(64) NOT NULL DEFAULT 'pending',
    scope VARCHAR(64) NOT NULL DEFAULT 'workflow',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_durable_workflows_owner_id ON durable_workflows(owner_id);
CREATE INDEX IF NOT EXISTS ix_durable_workflows_execution_id ON durable_workflows(execution_id);
CREATE INDEX IF NOT EXISTS ix_durable_workflows_status ON durable_workflows(status);
CREATE INDEX IF NOT EXISTS ix_durable_workflows_owner_created ON durable_workflows(owner_id, created_at);

CREATE TABLE IF NOT EXISTS saved_workflows (
    id UUID PRIMARY KEY,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    workflow_id VARCHAR(128) NOT NULL UNIQUE,
    name VARCHAR(200) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    category VARCHAR(32) NOT NULL DEFAULT 'long_running',
    definition_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    trigger_type VARCHAR(32) NOT NULL DEFAULT 'one_time',
    trigger_config_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    status VARCHAR(64) NOT NULL DEFAULT 'active',
    scope VARCHAR(64) NOT NULL DEFAULT 'workflow',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_saved_workflows_owner_id ON saved_workflows(owner_id);
CREATE INDEX IF NOT EXISTS ix_saved_workflows_workflow_id ON saved_workflows(workflow_id);
CREATE INDEX IF NOT EXISTS ix_saved_workflows_status ON saved_workflows(status);

CREATE TABLE IF NOT EXISTS workflow_schedules (
    id UUID PRIMARY KEY,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    schedule_id VARCHAR(128) NOT NULL UNIQUE,
    workflow_id VARCHAR(128) NOT NULL,
    workflow_type VARCHAR(128) NOT NULL DEFAULT 'scheduled_task',
    trigger_type VARCHAR(32) NOT NULL,
    config_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    triggered_count INTEGER NOT NULL DEFAULT 0,
    last_triggered_at TIMESTAMPTZ,
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    status VARCHAR(64) NOT NULL DEFAULT 'active',
    scope VARCHAR(64) NOT NULL DEFAULT 'workflow',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_workflow_schedules_owner_id ON workflow_schedules(owner_id);
CREATE INDEX IF NOT EXISTS ix_workflow_schedules_schedule_id ON workflow_schedules(schedule_id);
CREATE INDEX IF NOT EXISTS ix_workflow_schedules_workflow_id ON workflow_schedules(workflow_id);
CREATE INDEX IF NOT EXISTS ix_workflow_schedules_status ON workflow_schedules(status);

-- Phase 6.5: Execution Infrastructure & Reliability
CREATE TABLE IF NOT EXISTS durable_execution_records (
    id UUID PRIMARY KEY,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    execution_id VARCHAR(128) NOT NULL UNIQUE,
    request_id VARCHAR(128) NOT NULL,
    correlation_id VARCHAR(128),
    target VARCHAR(64) NOT NULL DEFAULT 'agent',
    operation VARCHAR(128) NOT NULL,
    agent_id VARCHAR(128) NOT NULL DEFAULT 'system',
    project_id VARCHAR(128),
    task_id VARCHAR(128),
    evaluation_status VARCHAR(32) NOT NULL DEFAULT 'not_evaluated',
    quality_score DOUBLE PRECISION,
    recovery_required BOOLEAN NOT NULL DEFAULT FALSE,
    error TEXT,
    cancel_requested BOOLEAN NOT NULL DEFAULT FALSE,
    cancel_reason TEXT,
    worker_id VARCHAR(128),
    lease_expires_at TIMESTAMPTZ,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(64) NOT NULL DEFAULT 'pending',
    scope VARCHAR(64) NOT NULL DEFAULT 'execution',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_durable_execution_records_execution_id ON durable_execution_records(execution_id);
CREATE INDEX IF NOT EXISTS ix_durable_execution_records_request_id ON durable_execution_records(request_id);
CREATE INDEX IF NOT EXISTS ix_durable_execution_records_status ON durable_execution_records(status);

CREATE TABLE IF NOT EXISTS evaluation_outcomes (
    id UUID PRIMARY KEY,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    evaluation_id VARCHAR(128) NOT NULL UNIQUE,
    execution_id VARCHAR(128),
    correlation_id VARCHAR(128),
    role VARCHAR(128) NOT NULL,
    input_request TEXT NOT NULL,
    expected_result TEXT NOT NULL,
    actual_result_json JSONB,
    evaluation TEXT NOT NULL,
    quality_score DOUBLE PRECISION NOT NULL DEFAULT 0,
    identified_deficiencies_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    recovery_recommendation VARCHAR(128) NOT NULL DEFAULT 'none',
    passed BOOLEAN NOT NULL DEFAULT TRUE,
    status VARCHAR(64) NOT NULL DEFAULT 'passed',
    scope VARCHAR(64) NOT NULL DEFAULT 'evaluation',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_evaluation_outcomes_evaluation_id ON evaluation_outcomes(evaluation_id);
CREATE INDEX IF NOT EXISTS ix_evaluation_outcomes_execution_id ON evaluation_outcomes(execution_id);
CREATE INDEX IF NOT EXISTS ix_evaluation_outcomes_status ON evaluation_outcomes(status);

CREATE TABLE IF NOT EXISTS resource_leases (
    id UUID PRIMARY KEY,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    lease_id VARCHAR(128) NOT NULL UNIQUE,
    resource VARCHAR(32) NOT NULL,
    holder VARCHAR(128),
    provider VARCHAR(128),
    project_id VARCHAR(128),
    agent_id VARCHAR(128),
    acquired_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    released_at TIMESTAMPTZ,
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    scope VARCHAR(64) NOT NULL DEFAULT 'resource',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_resource_leases_lease_id ON resource_leases(lease_id);
CREATE INDEX IF NOT EXISTS ix_resource_leases_status ON resource_leases(status);

CREATE TABLE IF NOT EXISTS provider_rate_limits (
    id UUID PRIMARY KEY,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    provider VARCHAR(128) NOT NULL UNIQUE,
    until TIMESTAMPTZ NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'limited',
    scope VARCHAR(64) NOT NULL DEFAULT 'resource',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_provider_rate_limits_status ON provider_rate_limits(status);

CREATE TABLE IF NOT EXISTS repository_index_snapshots (
    id UUID PRIMARY KEY,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    project_id VARCHAR(128) NOT NULL UNIQUE,
    schema_version INTEGER NOT NULL DEFAULT 2,
    index_version INTEGER NOT NULL DEFAULT 1,
    root_path TEXT NOT NULL,
    source_commit VARCHAR(128),
    fingerprint VARCHAR(128) NOT NULL DEFAULT '',
    snapshot_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    indexed_at TIMESTAMPTZ NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'indexed',
    scope VARCHAR(64) NOT NULL DEFAULT 'knowledge',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_repository_index_snapshots_project_id ON repository_index_snapshots(project_id);
CREATE INDEX IF NOT EXISTS ix_repository_index_snapshots_status ON repository_index_snapshots(status);

CREATE TABLE IF NOT EXISTS repository_index_files (
    id UUID PRIMARY KEY,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    project_id VARCHAR(128) NOT NULL,
    path VARCHAR(512) NOT NULL,
    content_hash VARCHAR(128) NOT NULL DEFAULT '',
    language VARCHAR(64) NOT NULL DEFAULT 'unknown',
    size_bytes INTEGER NOT NULL DEFAULT 0,
    symbols_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    imports_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    routes_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    tables_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    embedding_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    is_doc BOOLEAN NOT NULL DEFAULT FALSE,
    is_architecture_doc BOOLEAN NOT NULL DEFAULT FALSE,
    status VARCHAR(32) NOT NULL DEFAULT 'indexed',
    scope VARCHAR(64) NOT NULL DEFAULT 'knowledge',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_repository_index_files_project_id ON repository_index_files(project_id);
CREATE INDEX IF NOT EXISTS ix_repository_index_files_project_path ON repository_index_files(project_id, path);

CREATE TABLE IF NOT EXISTS repository_index_symbols (
    id UUID PRIMARY KEY,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    project_id VARCHAR(128) NOT NULL,
    file_path VARCHAR(512) NOT NULL,
    symbol_name VARCHAR(256) NOT NULL,
    symbol_kind VARCHAR(32) NOT NULL DEFAULT 'unknown',
    status VARCHAR(32) NOT NULL DEFAULT 'indexed',
    scope VARCHAR(64) NOT NULL DEFAULT 'knowledge',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_repository_index_symbols_project_name ON repository_index_symbols(project_id, symbol_name);

CREATE TABLE IF NOT EXISTS repository_index_dependencies (
    id UUID PRIMARY KEY,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    project_id VARCHAR(128) NOT NULL,
    source_path VARCHAR(512) NOT NULL,
    target VARCHAR(512) NOT NULL,
    dependency_type VARCHAR(32) NOT NULL DEFAULT 'import',
    status VARCHAR(32) NOT NULL DEFAULT 'indexed',
    scope VARCHAR(64) NOT NULL DEFAULT 'knowledge',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_repository_index_dependencies_project_source ON repository_index_dependencies(project_id, source_path);

CREATE TABLE IF NOT EXISTS agent_messages (
    id UUID PRIMARY KEY,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    message_id VARCHAR(128) NOT NULL UNIQUE,
    correlation_id VARCHAR(128),
    sender VARCHAR(128) NOT NULL,
    recipient VARCHAR(128) NOT NULL,
    message_type VARCHAR(64) NOT NULL,
    project_id VARCHAR(128),
    task_id VARCHAR(128),
    payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    retry_count INTEGER NOT NULL DEFAULT 0,
    expires_at TIMESTAMPTZ,
    acknowledged_at TIMESTAMPTZ,
    processed_at TIMESTAMPTZ,
    last_error TEXT,
    status VARCHAR(32) NOT NULL DEFAULT 'pending',
    scope VARCHAR(64) NOT NULL DEFAULT 'messaging',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_agent_messages_message_id ON agent_messages(message_id);
CREATE INDEX IF NOT EXISTS ix_agent_messages_recipient_status ON agent_messages(recipient, status);
CREATE INDEX IF NOT EXISTS ix_agent_messages_project_task ON agent_messages(project_id, task_id);

CREATE TABLE IF NOT EXISTS agent_message_receipts (
    id UUID PRIMARY KEY,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    message_id VARCHAR(128) NOT NULL,
    consumer_id VARCHAR(128) NOT NULL,
    processed_at TIMESTAMPTZ NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'processed',
    scope VARCHAR(64) NOT NULL DEFAULT 'messaging',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_agent_message_receipts_message_consumer ON agent_message_receipts(message_id, consumer_id);

CREATE TABLE IF NOT EXISTS background_jobs (
    id UUID PRIMARY KEY,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    job_id VARCHAR(128) NOT NULL UNIQUE,
    job_type VARCHAR(128) NOT NULL,
    payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    result_json JSONB,
    error TEXT,
    cancel_requested BOOLEAN NOT NULL DEFAULT FALSE,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 0,
    claimed_by VARCHAR(128),
    lease_expires_at TIMESTAMPTZ,
    progress DOUBLE PRECISION NOT NULL DEFAULT 0,
    progress_message TEXT,
    last_heartbeat_at TIMESTAMPTZ,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    status VARCHAR(32) NOT NULL DEFAULT 'queued',
    scope VARCHAR(64) NOT NULL DEFAULT 'jobs',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_background_jobs_job_id ON background_jobs(job_id);
CREATE INDEX IF NOT EXISTS ix_background_jobs_job_type ON background_jobs(job_type);
CREATE INDEX IF NOT EXISTS ix_background_jobs_status ON background_jobs(status);

CREATE TABLE IF NOT EXISTS background_workers (
    id UUID PRIMARY KEY,
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    worker_id VARCHAR(128) NOT NULL UNIQUE,
    queue VARCHAR(128) NOT NULL DEFAULT 'default',
    current_job_id VARCHAR(128),
    capabilities_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    registered_at TIMESTAMPTZ NOT NULL,
    last_heartbeat_at TIMESTAMPTZ NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'online',
    scope VARCHAR(64) NOT NULL DEFAULT 'jobs',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_background_workers_worker_id ON background_workers(worker_id);
CREATE INDEX IF NOT EXISTS ix_background_workers_queue_status ON background_workers(queue, status);

-- ============================================================================
-- Phase 7: Personalised Memory and Knowledge Management
-- ============================================================================

CREATE TABLE IF NOT EXISTS memories (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    content TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    memory_type VARCHAR(32) NOT NULL DEFAULT 'semantic',
    source_type VARCHAR(32) NOT NULL DEFAULT 'user',
    source_id VARCHAR(128),
    project_id VARCHAR(128),
    tags_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    structured_data JSONB NOT NULL DEFAULT '{}'::jsonb,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    importance DOUBLE PRECISION NOT NULL DEFAULT 0.5,
    confidence DOUBLE PRECISION NOT NULL DEFAULT 0.8,
    approval_status VARCHAR(32) NOT NULL DEFAULT 'approved',
    access_count INTEGER NOT NULL DEFAULT 0,
    last_accessed_at TIMESTAMPTZ,
    expiration_at TIMESTAMPTZ,
    search_text TEXT NOT NULL DEFAULT '',
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    scope VARCHAR(64) NOT NULL DEFAULT 'personal',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_memories_owner_id ON memories(owner_id);
CREATE INDEX IF NOT EXISTS ix_memories_memory_type ON memories(memory_type);
CREATE INDEX IF NOT EXISTS ix_memories_source_id ON memories(source_id);
CREATE INDEX IF NOT EXISTS ix_memories_project_id ON memories(project_id);
CREATE INDEX IF NOT EXISTS ix_memories_expiration_at ON memories(expiration_at);
CREATE INDEX IF NOT EXISTS ix_memories_status ON memories(status);
CREATE INDEX IF NOT EXISTS ix_memories_scope ON memories(scope);
CREATE INDEX IF NOT EXISTS ix_memories_owner_status ON memories(owner_id, status);
CREATE INDEX IF NOT EXISTS ix_memories_owner_type ON memories(owner_id, memory_type);
CREATE INDEX IF NOT EXISTS ix_memories_project_status ON memories(project_id, status);
CREATE INDEX IF NOT EXISTS ix_memories_search_text_fts ON memories USING GIN (to_tsvector('simple', search_text));

CREATE TABLE IF NOT EXISTS memory_embeddings (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    memory_id UUID NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    model VARCHAR(128) NOT NULL DEFAULT 'nexus-hash-v1',
    dimensions INTEGER NOT NULL DEFAULT 256,
    embedding_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    embedding_vector vector(256),
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    scope VARCHAR(64) NOT NULL DEFAULT 'memory',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_memory_embeddings_memory_model UNIQUE (memory_id, model)
);
CREATE INDEX IF NOT EXISTS ix_memory_embeddings_owner_id ON memory_embeddings(owner_id);
CREATE INDEX IF NOT EXISTS ix_memory_embeddings_memory_id ON memory_embeddings(memory_id);
CREATE INDEX IF NOT EXISTS ix_memory_embeddings_status ON memory_embeddings(status);
CREATE INDEX IF NOT EXISTS ix_memory_embeddings_memory_model ON memory_embeddings(memory_id, model);
CREATE INDEX IF NOT EXISTS ix_memory_embeddings_vector ON memory_embeddings USING hnsw (embedding_vector vector_cosine_ops);

CREATE TABLE IF NOT EXISTS memory_sources (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    memory_id UUID NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    source_type VARCHAR(32) NOT NULL DEFAULT 'user',
    source_id VARCHAR(255),
    title VARCHAR(255) NOT NULL DEFAULT '',
    excerpt TEXT NOT NULL DEFAULT '',
    occurred_at TIMESTAMPTZ,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    scope VARCHAR(64) NOT NULL DEFAULT 'memory',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_memory_sources_owner_id ON memory_sources(owner_id);
CREATE INDEX IF NOT EXISTS ix_memory_sources_memory_id ON memory_sources(memory_id);
CREATE INDEX IF NOT EXISTS ix_memory_sources_source_id ON memory_sources(source_id);
CREATE INDEX IF NOT EXISTS ix_memory_sources_status ON memory_sources(status);
CREATE INDEX IF NOT EXISTS ix_memory_sources_memory_created ON memory_sources(memory_id, created_at);

CREATE TABLE IF NOT EXISTS memory_relationships (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    source_memory_id UUID NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    target_memory_id UUID NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    relationship_type VARCHAR(32) NOT NULL DEFAULT 'related_to',
    confidence DOUBLE PRECISION NOT NULL DEFAULT 0.8,
    rationale TEXT NOT NULL DEFAULT '',
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    scope VARCHAR(64) NOT NULL DEFAULT 'memory',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_memory_relationships_owner_id ON memory_relationships(owner_id);
CREATE INDEX IF NOT EXISTS ix_memory_relationships_source_memory_id ON memory_relationships(source_memory_id);
CREATE INDEX IF NOT EXISTS ix_memory_relationships_target_memory_id ON memory_relationships(target_memory_id);
CREATE INDEX IF NOT EXISTS ix_memory_relationships_relationship_type ON memory_relationships(relationship_type);
CREATE INDEX IF NOT EXISTS ix_memory_relationships_status ON memory_relationships(status);
CREATE INDEX IF NOT EXISTS ix_memory_relationships_source_type ON memory_relationships(source_memory_id, relationship_type);
CREATE INDEX IF NOT EXISTS ix_memory_relationships_target_type ON memory_relationships(target_memory_id, relationship_type);

CREATE TABLE IF NOT EXISTS memory_access_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID REFERENCES users(id) ON DELETE SET NULL,
    memory_id UUID NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    access_type VARCHAR(32) NOT NULL DEFAULT 'retrieve',
    query TEXT NOT NULL DEFAULT '',
    score DOUBLE PRECISION,
    context_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    accessed_at TIMESTAMPTZ NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'logged',
    scope VARCHAR(64) NOT NULL DEFAULT 'memory',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_memory_access_logs_owner_id ON memory_access_logs(owner_id);
CREATE INDEX IF NOT EXISTS ix_memory_access_logs_memory_id ON memory_access_logs(memory_id);
CREATE INDEX IF NOT EXISTS ix_memory_access_logs_status ON memory_access_logs(status);
CREATE INDEX IF NOT EXISTS ix_memory_access_logs_memory_accessed ON memory_access_logs(memory_id, accessed_at);
