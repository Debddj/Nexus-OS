// ═══════════════════════════════════════════════════════════════
// NEXUS OS — Core Type Definitions
// ═══════════════════════════════════════════════════════════════

// ── Auth ──────────────────────────────────────────────────────
export interface AuthUser {
  id: string
  email: string
  displayName?: string
  role?: string
  isActive?: boolean
  createdAt?: string
}

export interface LoginCredentials {
  email: string
  password: string
}

export interface AuthSession {
  user: AuthUser
  expiresAt?: string
}

// ── Standard Real-Time Event Schema ───────────────────────────
export interface StandardEvent<TPayload = Record<string, unknown>> {
  event_id: string
  event_type: string
  task_id?: string | null
  agent_id?: string | null
  timestamp: string
  payload: TPayload
}

// ── Models ────────────────────────────────────────────────────
export interface ModelConfig {
  id: string
  modelId?: string
  provider: 'openai' | 'anthropic' | 'ollama' | 'groq' | 'mistral' | 'google' | 'custom' | string
  displayName: string
  modelName?: string
  litellmModel?: string
  capabilities: ModelCapability[]
  defaultParams: ModelParams
  contextWindow: number
  supportsStreaming?: boolean
  supportsVision?: boolean
  supportsStructuredOutput?: boolean
  metadataVerified?: boolean
  costPer1kInput: number
  costPer1kOutput: number
  isEnabled: boolean
  isLocal: boolean
  apiBase?: string
  status: ModelStatus
  healthStatus?: ModelStatus
  latencyMs?: number
  errorCount?: number
  rateLimitRemaining?: number | null
  lastCheckedAt?: string | null
  lastError?: string | null
  tokensUsed?: number
}

export type ModelCapability =
  | 'chat'
  | 'code'
  | 'coding'
  | 'vision'
  | 'reasoning'
  | 'tools'
  | 'tool_calling'
  | 'streaming'
  | 'json_mode'
  | 'structured_output'
  | string
export type ModelStatus = 'online' | 'offline' | 'degraded' | 'unknown' | 'configured' | 'unconfigured' | 'local_configured'

export interface ModelParams {
  temperature: number
  maxTokens: number
  topP?: number
  frequencyPenalty?: number
  presencePenalty?: number
}

// ── Agents ────────────────────────────────────────────────────
export interface AgentDefinition {
  id: string
  slug?: string
  name: string
  description: string
  systemPrompt: string
  defaultModelId: string
  tools: string[]
  personality: AgentPersonality
  isEnabled: boolean
  status: AgentStatus
  currentTask?: string
  executionCount: number
}

export interface AgentPersonality {
  tone: 'formal' | 'casual' | 'technical' | 'friendly'
  verbosity: 'concise' | 'balanced' | 'detailed'
  creativity: number // 0.0 - 1.0
}

export type AgentStatus = 'idle' | 'running' | 'thinking' | 'executing' | 'waiting' | 'error'

export interface AgentExecution {
  id: string
  agentId: string
  taskDescription: string
  status: 'pending' | 'running' | 'success' | 'failed'
  inputData?: Record<string, unknown>
  outputData?: Record<string, unknown>
  modelId: string
  tokenUsage?: TokenUsage
  durationMs?: number
  error?: string
  createdAt: string
  completedAt?: string
}

// ── Chat ──────────────────────────────────────────────────────
export interface Conversation {
  id: string
  workspaceId?: string
  projectId?: string
  title: string
  summary?: string
  modelId: string
  agentId?: string
  messageCount: number
  createdAt: string
  updatedAt: string
}

export interface Message {
  id: string
  conversationId: string
  role: 'user' | 'assistant' | 'system' | 'tool'
  content: string
  modelId?: string
  routedModelId?: string
  agentId?: string
  fallbackUsed?: boolean
  routingReason?: string
  providerStatus?: string
  costUsd?: number
  toolCalls?: ToolCall[]
  toolResults?: ToolResult[]
  tokenUsage?: TokenUsage
  latencyMs?: number
  createdAt: string
}

export interface ToolCall {
  id: string
  name: string
  arguments: Record<string, unknown>
}

export interface ToolResult {
  toolCallId: string
  content: string
  isError: boolean
}

export interface TokenUsage {
  promptTokens: number
  completionTokens: number
  totalTokens: number
  cost?: number
}

// ── Memory ────────────────────────────────────────────────────
export interface Memory {
  id: string
  workspaceId?: string
  type: MemoryType
  content: string
  summary?: string
  title?: string
  excerpt?: string
  sourceType: string
  sourceId?: string
  projectId?: string
  scope: string
  status: string
  approvalStatus: string
  importance: number
  confidence: number
  accessCount: number
  lastAccessedAt?: string
  expirationAt?: string
  tags: string[]
  metadata: Record<string, unknown>
  structuredData: Record<string, unknown>
  sourcesCount?: number
  score?: number
  semanticScore?: number
  keywordScore?: number
  matchedTerms?: string[]
  reason?: string
  sources?: MemorySource[]
  relationships?: MemoryRelationship[]
  accessLogs?: MemoryAccessLog[]
  createdAt: string
  updatedAt: string
}

export type MemoryType = 'semantic' | 'episodic' | 'procedural' | 'project' | 'personal' | 'conversation'

export interface MemorySource {
  id: string
  memoryId: string
  sourceType: string
  sourceId?: string
  title?: string
  excerpt?: string
  occurredAt?: string
  metadata: Record<string, unknown>
  createdAt?: string
}

export interface MemoryRelationship {
  id: string
  sourceMemoryId: string
  targetMemoryId: string
  relationshipType: string
  confidence: number
  rationale?: string
  status: string
  metadata: Record<string, unknown>
}

export interface MemoryAccessLog {
  id: string
  memoryId: string
  accessType: string
  query?: string
  score?: number
  accessedAt?: string
}

export interface MemorySettings {
  autoCaptureEnabled: boolean
  approvalRequired: boolean
  approvalImportanceThreshold: number
  autoCaptureTypes: string[]
  minConfidence: number
  maxMemoriesPerExtraction: number
  retentionDays: number | null
  consolidationEnabled: boolean
  duplicateThreshold: number
  contradictionThreshold: number
  contradictionImportanceThreshold: number
}

export interface MemoryContradiction {
  relationshipId: string
  sourceMemoryId: string
  targetMemoryId: string
  sourceContent: string
  targetContent: string
  sourceType: string
  targetType: string
  score: number
  rationale?: string
  requiresUserResolution: boolean
  status: string
}

export interface MemoryConsolidationReport {
  applied: boolean
  duplicatesFound: Array<Record<string, unknown>>
  mergedIds: string[]
  contradictions: MemoryContradiction[]
  relationshipsCreated: Array<Record<string, unknown>>
  outdatedIds: string[]
}

export interface KnowledgeNode {
  id: string
  label: string
  type: KnowledgeNodeType
  data: Record<string, unknown>
  connections: number
  importance: number
}

export type KnowledgeNodeType =
  | 'project' | 'repository' | 'concept' | 'person'
  | 'agent' | 'model' | 'note' | 'task' | 'file'
  | 'conversation' | 'memory' | 'topic'

export interface KnowledgeEdge {
  id: string
  source: string
  target: string
  relationship: string
  weight: number
}

// ── Workspace ─────────────────────────────────────────────────
export interface Workspace {
  id: string
  name: string
  slug: string
  description?: string
  icon: string
  color: string
  settings: Record<string, unknown>
  createdAt: string
}

// ── Projects ──────────────────────────────────────────────────
export interface Project {
  id: string
  workspaceId: string
  name: string
  description?: string
  status: 'active' | 'archived' | 'completed'
  repositoryUrl?: string
  taskCount: number
  createdAt: string
}

export interface Task {
  id: string
  projectId: string
  title: string
  description?: string
  status: TaskStatus
  priority: TaskPriority
  assigneeType?: 'user' | 'agent'
  assigneeId?: string
  parentTaskId?: string
  labels: string[]
  dueDate?: string
  sortOrder: number
  createdAt: string
  completedAt?: string
}

export type TaskStatus = 'backlog' | 'todo' | 'in_progress' | 'review' | 'done'
export type TaskPriority = 'critical' | 'high' | 'medium' | 'low'

// ── Notes ─────────────────────────────────────────────────────
export interface Note {
  id: string
  workspaceId?: string
  projectId?: string
  title: string
  content: string
  contentType: 'markdown'
  tags: string[]
  isPinned: boolean
  createdAt: string
  updatedAt: string
}

// ── Events ────────────────────────────────────────────────────
export type NexusEvent =
  | { type: 'brain.thinking'; payload: { taskId: string; phase: string } }
  | { type: 'brain.decided'; payload: { model: string; agent: string } }
  | { type: 'agent.started'; payload: { agentId: string; task: string } }
  | { type: 'agent.progress'; payload: { agentId: string; progress: number; message: string } }
  | { type: 'agent.completed'; payload: { agentId: string; result: unknown } }
  | { type: 'agent.error'; payload: { agentId: string; error: string } }
  | { type: 'model.inference'; payload: { modelId: string; tokens: number; latencyMs: number } }
  | { type: 'model.status'; payload: { modelId: string; status: ModelStatus } }
  | { type: 'memory.created'; payload: { memoryId: string; type: MemoryType } }
  | { type: 'memory.accessed'; payload: { memoryId: string } }
  | { type: 'notification'; payload: NexusNotification }
  | { type: 'metrics.update'; payload: SystemMetrics }
  | { type: 'chat.token'; payload: { conversationId: string; token: string } }
  | { type: 'chat.done'; payload: { conversationId: string; messageId: string } }

// ── Notifications ─────────────────────────────────────────────
export interface NexusNotification {
  id: string
  title: string
  body: string
  level: 'info' | 'success' | 'warning' | 'error'
  source?: string
  actionUrl?: string
  isRead: boolean
  createdAt: string
}

// ── Metrics ───────────────────────────────────────────────────
export interface SystemMetrics {
  cpuPercent: number
  memoryPercent: number
  gpuPercent?: number
  vramPercent?: number
  activeAgents: number
  totalTokensToday: number
  totalCostToday: number
  requestsToday: number
  avgLatencyMs: number
  memoryCount: number
}

// ── MCP ───────────────────────────────────────────────────────
export interface MCPServer {
  id: string
  name: string
  description?: string
  transport: 'stdio' | 'sse' | 'http'
  tools: MCPTool[]
  isEnabled: boolean
  healthStatus: 'healthy' | 'unhealthy' | 'unknown'
  lastHealthCheck?: string
}

export interface MCPTool {
  name: string
  description: string
  inputSchema: Record<string, unknown>
}

// ── Automation ────────────────────────────────────────────────
export interface Automation {
  id: string
  workspaceId?: string
  name: string
  description?: string
  triggerType: 'cron' | 'webhook' | 'event' | 'manual'
  triggerConfig: Record<string, unknown>
  flowDefinition: Record<string, unknown>
  isEnabled: boolean
  lastRunAt?: string
  runCount: number
}

// ── Navigation ────────────────────────────────────────────────
export type DockItem = {
  id: string
  label: string
  icon: string
  href: string
  badge?: number
}

export type BrainState = 'idle' | 'thinking' | 'planning' | 'retrieving' | 'executing' | 'communicating' | 'error'

// ── Settings & Activity ───────────────────────────────────────
export interface SystemSettings {
  defaultModelId: string
  defaultWorkspaceId?: string
  temperature: number
  maxTokens?: number
  streamResponses?: boolean
  theme?: string
  notificationsEnabled?: boolean
  apiKeysConfigured?: Record<string, boolean>
  [key: string]: unknown
}

export interface ActivityLogEntry {
  id: string
  action: string
  resourceType?: string
  resourceId?: string
  actor?: string
  details?: Record<string, unknown>
  timestamp: string
}

export interface UsageMetricItem {
  modelId: string
  runs: number
  tokensUsed: number
  costUsd: number
}

export interface DashboardSummary {
  metrics: SystemMetrics
  usage?: UsageMetricItem[]
}

// ── Phase 2: Routing, Budgets & Benchmarks ────────────────────
export interface RoutingRequest {
  prompt: string
  requiredCapabilities?: string[]
  minContextWindow?: number
  maxCostUsd?: number
  preferredModelId?: string
  scopeType?: BudgetScope
  scopeId?: string
}

export interface RoutingDecision {
  selectedModel: string
  fallbackChain: string[]
  taskType: string
  reason: string
  estimatedCostUsd: number
}

export type BudgetScope = 'request' | 'agent' | 'project' | 'workflow' | 'global'
export type BudgetPeriod = 'per_request' | 'daily' | 'monthly' | 'total'

export interface BudgetRecord {
  id: string
  scopeType: BudgetScope
  scopeId: string
  limitUsd: number
  spentUsd: number
  remainingUsd?: number
  utilizationPercent?: number
  period: BudgetPeriod
  hardLimit: boolean
  periodStart?: string
  status: string
  createdAt?: string
  updatedAt?: string
}

export interface BudgetCheckResult {
  allowed: boolean
  reason?: string
  blockedScope?: string | null
  estimatedCostUsd?: number
  remainingByScope?: Record<string, number>
}

export type BenchmarkCategory =
  | 'coding'
  | 'reasoning'
  | 'tool_calling'
  | 'structured_outputs'
  | 'error_correction'
  | 'context_retention'

export interface BenchmarkResult {
  id: string
  modelId: string
  suiteName: string
  category: BenchmarkCategory
  score: number
  passedCases: number
  totalCases: number
  avgLatencyMs: number
  totalCostUsd: number
  details?: Record<string, unknown>
  status?: string
  createdAt?: string
}

// ── Phase 3: Terminal & Tool Execution ────────────────────────
export type TerminalConnectionState = 'connecting' | 'connected' | 'error' | 'closed'

export interface TerminalSession {
  sessionId: string
  projectId: string
  status: string
  sandboxId?: string | null
  wsUrl?: string
  workdir?: string
  rootless?: boolean
  createdAt?: string
  expiresAt?: string
}

export type TerminalServerFrame =
  | {
      type: 'connected'
      session_id: string
      project_id: string
      workdir: string
      rootless?: boolean
    }
  | {
      type: 'stdout'
      session_id: string
      data: string
    }
  | {
      type: 'stderr'
      session_id: string
      data: string
    }
  | {
      type: 'exit'
      session_id: string
      exit_code: number
      timed_out?: boolean
      duration_ms?: number
    }
  | {
      type: 'error'
      session_id?: string
      code?: string
      message: string
    }
  | {
      type: 'closed'
      session_id?: string
      reason?: string
    }
  | {
      type: 'pong'
    }

export type TerminalClientFrame =
  | {
      type: 'exec'
      command: string
      timeout_seconds?: number
    }
  | {
      type: 'input'
      data: string
    }
  | {
      type: 'resize'
      cols: number
      rows: number
    }
  | {
      type: 'signal'
      signal: 'SIGINT' | 'SIGTERM' | 'SIGKILL' | string
    }
  | {
      type: 'terminate'
    }
  | {
      type: 'ping'
    }

export type ToolPermissionLevel = 'read' | 'workspace_write' | 'sensitive'

export type ToolExecutionEnvironment =
  | 'workspace_jailed'
  | 'sandbox_container'
  | 'browser_sandbox'
  | 'external_adapter'
  | 'control_plane'
  | string

export interface ToolErrorPolicy {
  retryable: boolean
  maxRetries: number
  failClosed: boolean
  errorCodes: string[]
}

export interface ToolApprovalPolicy {
  requiresApproval: boolean
  approvalActions: string[]
  reasonTemplate: string
}

export interface ToolDefinition {
  identifier: string
  description: string
  inputSchema: Record<string, unknown>
  outputSchema: Record<string, unknown>
  permissionRequirements: ToolPermissionLevel
  actionPermissions?: Record<string, ToolPermissionLevel>
  executionEnvironment: ToolExecutionEnvironment
  timeoutSeconds: number
  errorHandling: ToolErrorPolicy
  approvalRequirements: ToolApprovalPolicy
}

export interface ToolInvokeRequest {
  agentId?: string
  action: string
  arguments: Record<string, unknown>
  projectId?: string
  taskId?: string
  approvalId?: string | null
  timeoutSeconds?: number
}

export interface ToolInvokeResult {
  invocationId: string
  toolId: string
  action: string
  status: string
  success?: boolean
  exitCode?: number | null
  output?: unknown
  error?: string | null
  durationMs?: number | null
  approvalId?: string | null
  resource?: string | null
  reason?: string | null
}

export interface ToolExecutionRecord {
  invocationId: string
  callingAgent: string
  toolId: string
  action: string
  sanitizedInput: Record<string, unknown>
  startedAt?: string | null
  endedAt?: string | null
  durationMs?: number | null
  outputReference?: string | null
  outputSummary?: unknown
  exitCode?: number | null
  error?: string | null
  permissionLevel: ToolPermissionLevel | string
  permissionDecision: string
  approvalId?: string | null
  status: string
}

// ── Phase 4: Central Intelligence & Orchestration ─────────────
export interface IntentClassifyResult {
  category: string
  autonomyLevel: string
  requiredPermission: string
  requiresApproval: boolean
  confidence: number
  rationale: string
  signals: string[]
}

export interface OrchestrationCheckpoint {
  checkpointId: string
  threadId: string
  parentCheckpointId?: string | null
  nodeName: string
  stepNumber: number
  interruptType?: string | null
  interruptPayload?: Record<string, unknown> | null
  status: string
  createdAt: string
}

export interface OrchestrationRun {
  threadId: string
  requestId: string
  source: string
  userRequest: string
  intent: string
  workflowType: string
  activeNode: string
  currentAgent?: string | null
  delegationReason: string
  assignedAgents: string[]
  approvalRequired: boolean
  approvalStatus: string
  approvalId?: string | null
  clarificationRequired: boolean
  clarificationQuestion?: string | null
  pendingInterrupt?: Record<string, unknown> | null
  executionPlan: Record<string, unknown>
  completedTasks: Record<string, unknown>[]
  failedTasks: Record<string, unknown>[]
  toolInvocations: Record<string, unknown>[]
  evaluation: Record<string, unknown>
  nodeHistory: Record<string, unknown>[]
  loopIteration: number
  maxIterations: number
  tokensUsed: number
  costUsd: number
  error?: string | null
  status: string
  finalResponse: string
  engine: string
  startedAt?: string | null
  completedAt?: string | null
}
