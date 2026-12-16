// ═══════════════════════════════════════════════════════════════
// NEXUS OS — Core Type Definitions
// ═══════════════════════════════════════════════════════════════

// ── Models ────────────────────────────────────────────────────
export interface ModelConfig {
  id: string
  provider: 'openai' | 'anthropic' | 'ollama' | 'groq' | 'mistral' | 'google' | 'custom'
  displayName: string
  capabilities: ModelCapability[]
  defaultParams: ModelParams
  contextWindow: number
  costPer1kInput: number
  costPer1kOutput: number
  isEnabled: boolean
  isLocal: boolean
  apiBase?: string
  status: ModelStatus
  latencyMs?: number
  tokensUsed?: number
}

export type ModelCapability = 'chat' | 'code' | 'vision' | 'reasoning' | 'tools' | 'streaming' | 'json_mode'
export type ModelStatus = 'online' | 'offline' | 'degraded' | 'unknown'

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

export type AgentStatus = 'idle' | 'thinking' | 'executing' | 'waiting' | 'error'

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
  agentId?: string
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
  sourceType: 'conversation' | 'agent' | 'user' | 'system'
  sourceId?: string
  importance: number
  accessCount: number
  lastAccessedAt?: string
  tags: string[]
  metadata: Record<string, unknown>
  createdAt: string
  updatedAt: string
}

export type MemoryType = 'semantic' | 'episodic' | 'procedural' | 'project' | 'personal' | 'conversation'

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
