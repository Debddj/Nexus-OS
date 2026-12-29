/**
 * Nexus OS — Typed Central HTTP & Streaming API Client
 */

import type {
  ActivityLogEntry,
  AgentDefinition,
  AgentExecution,
  AuthUser,
  Automation,
  BenchmarkCategory,
  BenchmarkResult,
  BudgetCheckResult,
  BudgetPeriod,
  BudgetRecord,
  BudgetScope,
  Conversation,
  DashboardSummary,
  IntentClassifyResult,
  KnowledgeEdge,
  KnowledgeNode,
  LoginCredentials,
  MCPServer,
  Memory,
  MemoryAccessLog,
  MemoryConsolidationReport,
  MemoryContradiction,
  MemoryRelationship,
  MemorySettings,
  MemorySource,
  MemoryType,
  Message,
  ModelConfig,
  Note,
  OrchestrationCheckpoint,
  OrchestrationRun,
  Project,
  RoutingDecision,
  RoutingRequest,
  SystemMetrics,
  SystemSettings,
  Task,
  TaskPriority,
  TaskStatus,
  TerminalSession,
  ToolDefinition,
  ToolExecutionRecord,
  ToolInvokeRequest,
  ToolInvokeResult,
  ToolPermissionLevel,
  UsageMetricItem,
} from '@/types'

function resolveApiBaseUrl(): string {
  const raw = (process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000').replace(/\/+$/, '')
  return raw.endsWith('/api/v1') ? raw : `${raw}/api/v1`
}

export const API_BASE_URL = resolveApiBaseUrl()

// ── Structured Error Handling ─────────────────────────────────

export class ApiError extends Error {
  public readonly status: number
  public readonly statusText: string
  public readonly code: string
  public readonly detail: string
  public readonly data?: unknown

  constructor(params: {
    status: number
    statusText: string
    code?: string
    detail: string
    data?: unknown
  }) {
    super(params.detail)
    this.name = 'ApiError'
    this.status = params.status
    this.statusText = params.statusText
    this.code = params.code || `HTTP_${params.status}`
    this.detail = params.detail
    this.data = params.data
  }
}

export function isApiError(err: unknown): err is ApiError {
  return err instanceof ApiError
}

// ── Interceptors & Auth Callback ──────────────────────────────

export interface RequestContext {
  url: string
  endpoint: string
  init: RequestInit
}

export type RequestInterceptor = (
  ctx: RequestContext
) => RequestContext | Promise<RequestContext>

export type ResponseInterceptor = (
  response: Response,
  data: unknown
) => unknown | Promise<unknown>

const requestInterceptors: RequestInterceptor[] = []
const responseInterceptors: ResponseInterceptor[] = []
let unauthorizedHandler: (() => void) | null = null

export function addRequestInterceptor(interceptor: RequestInterceptor): () => void {
  requestInterceptors.push(interceptor)
  return () => {
    const idx = requestInterceptors.indexOf(interceptor)
    if (idx >= 0) requestInterceptors.splice(idx, 1)
  }
}

export function addResponseInterceptor(interceptor: ResponseInterceptor): () => void {
  responseInterceptors.push(interceptor)
  return () => {
    const idx = responseInterceptors.indexOf(interceptor)
    if (idx >= 0) responseInterceptors.splice(idx, 1)
  }
}

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler
}

// ── Core Request Options & Validation ─────────────────────────

export interface ApiRequestOptions<T = unknown> extends RequestInit {
  validate?: (data: unknown) => data is T
  skipAuthRedirect?: boolean
}

function extractErrorDetail(payload: unknown, fallback: string): { detail: string; code?: string } {
  if (typeof payload === 'string' && payload.trim()) {
    return { detail: payload }
  }
  if (payload && typeof payload === 'object') {
    const obj = payload as Record<string, unknown>
    const code = typeof obj.code === 'string' ? obj.code : undefined
    if (typeof obj.detail === 'string') return { detail: obj.detail, code }
    if (Array.isArray(obj.detail)) {
      const messages = obj.detail
        .map((item) =>
          item && typeof item === 'object' && 'msg' in item
            ? String((item as Record<string, unknown>).msg)
            : JSON.stringify(item)
        )
        .join('; ')
      if (messages) return { detail: messages, code }
    }
    if (typeof obj.message === 'string') return { detail: obj.message, code }
    if (typeof obj.error === 'string') return { detail: obj.error, code }
  }
  return { detail: fallback }
}

async function parseResponseBody(response: Response): Promise<unknown> {
  if (response.status === 204 || response.status === 205) {
    return undefined
  }
  const contentType = response.headers.get('content-type') || ''
  const raw = await response.text()
  if (!raw) return undefined
  if (contentType.includes('application/json') || raw.trim().startsWith('{') || raw.trim().startsWith('[')) {
    try {
      return JSON.parse(raw)
    } catch {
      return raw
    }
  }
  return raw
}

export async function fetchApi<T>(
  endpoint: string,
  options: ApiRequestOptions<T> = {}
): Promise<T> {
  const { validate, skipAuthRedirect, ...fetchInit } = options
  const normalizedEndpoint = endpoint.startsWith('/') ? endpoint : `/${endpoint}`
  const initialUrl = `${API_BASE_URL}${normalizedEndpoint}`

  const headers = new Headers(fetchInit.headers)
  if (!(fetchInit.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  if (!headers.has('Accept')) {
    headers.set('Accept', 'application/json')
  }

  let ctx: RequestContext = {
    url: initialUrl,
    endpoint: normalizedEndpoint,
    init: {
      ...fetchInit,
      headers,
      credentials: 'include',
    },
  }

  for (const interceptor of requestInterceptors) {
    ctx = await interceptor(ctx)
  }

  let response: Response
  try {
    response = await fetch(ctx.url, ctx.init)
  } catch (err) {
    throw new ApiError({
      status: 0,
      statusText: 'Network Error',
      code: 'NETWORK_ERROR',
      detail: err instanceof Error ? err.message : 'Unable to reach Nexus OS API',
    })
  }

  let data = await parseResponseBody(response)

  if (!response.ok) {
    if (response.status === 401 && !skipAuthRedirect && unauthorizedHandler) {
      unauthorizedHandler()
    }
    const { detail, code } = extractErrorDetail(
      data,
      `Request failed with status ${response.status} ${response.statusText}`
    )
    throw new ApiError({
      status: response.status,
      statusText: response.statusText,
      code,
      detail,
      data,
    })
  }

  for (const interceptor of responseInterceptors) {
    data = await interceptor(response, data)
  }

  if (validate && !validate(data)) {
    throw new ApiError({
      status: response.status,
      statusText: 'Validation Error',
      code: 'RESPONSE_VALIDATION_ERROR',
      detail: `Response from ${normalizedEndpoint} failed client validation`,
      data,
    })
  }

  return data as T
}

// ── Streaming / SSE Fetch Helper ──────────────────────────────

export interface StreamCallbacks {
  onEvent: (eventName: string, data: unknown) => void
  onError?: (error: Error) => void
  onComplete?: () => void
}

export async function streamApi(
  endpoint: string,
  options: ApiRequestOptions & StreamCallbacks
): Promise<void> {
  const { onEvent, onError, onComplete, skipAuthRedirect, ...fetchInit } = options
  const normalizedEndpoint = endpoint.startsWith('/') ? endpoint : `/${endpoint}`
  const url = `${API_BASE_URL}${normalizedEndpoint}`

  const headers = new Headers(fetchInit.headers)
  if (!(fetchInit.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  headers.set('Accept', 'text/event-stream, application/json')

  try {
    const response = await fetch(url, {
      ...fetchInit,
      headers,
      credentials: 'include',
    })

    if (!response.ok) {
      if (response.status === 401 && !skipAuthRedirect && unauthorizedHandler) {
        unauthorizedHandler()
      }
      const errBody = await parseResponseBody(response)
      const { detail, code } = extractErrorDetail(errBody, `Stream failed (${response.status})`)
      throw new ApiError({
        status: response.status,
        statusText: response.statusText,
        code,
        detail,
        data: errBody,
      })
    }

    const contentType = response.headers.get('content-type') || ''
    if (contentType.includes('application/json')) {
      const json = await response.json()
      onEvent('message', json)
      onComplete?.()
      return
    }

    if (!response.body) {
      throw new Error('Streaming response body is unavailable')
    }

    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    let currentEvent = 'message'

    while (true) {
      const { done, value } = await reader.read()
      if (done) break

      buffer += decoder.decode(value, { stream: true })
      const lines = buffer.split(/\r?\n/)
      buffer = lines.pop() ?? ''

      for (const line of lines) {
        if (line.startsWith('event:')) {
          currentEvent = line.slice(6).trim() || 'message'
        } else if (line.startsWith('data:')) {
          const rawData = line.slice(5).trim()
          if (rawData === '[DONE]') {
            onEvent('done', { done: true })
            continue
          }
          try {
            onEvent(currentEvent, JSON.parse(rawData))
          } catch {
            onEvent(currentEvent, rawData)
          }
          currentEvent = 'message'
        }
      }
    }

    onComplete?.()
  } catch (err) {
    const error = err instanceof Error ? err : new Error(String(err))
    onError?.(error)
    throw error
  }
}

// ── Shape Normalizers (snake_case <-> camelCase) ──────────────

type RawRecord = Record<string, unknown>

function asRecord(value: unknown): RawRecord {
  return value && typeof value === 'object' ? (value as RawRecord) : {}
}

function asArray<T>(value: unknown, mapper: (item: unknown) => T): T[] {
  if (Array.isArray(value)) return value.map(mapper)
  if (value && typeof value === 'object') {
    const r = value as RawRecord
    if (Array.isArray(r.items)) return r.items.map(mapper)
    if (Array.isArray(r.results)) return r.results.map(mapper)
    if (Array.isArray(r.events)) return r.events.map(mapper)
    if (Array.isArray(r.data)) return r.data.map(mapper)
  }
  return []
}

function str(v: unknown, fallback = ''): string {
  return typeof v === 'string' ? v : v != null ? String(v) : fallback
}

function num(v: unknown, fallback = 0): number {
  return typeof v === 'number' && !Number.isNaN(v) ? v : fallback
}

function bool(v: unknown, fallback = false): boolean {
  return typeof v === 'boolean' ? v : fallback
}

export function normalizeAuthUser(raw: unknown): AuthUser {
  const r = asRecord(raw)
  const userObj = r.user && typeof r.user === 'object' ? asRecord(r.user) : r
  return {
    id: str(userObj.id),
    email: str(userObj.email),
    displayName: str(userObj.displayName ?? userObj.display_name ?? userObj.name ?? userObj.email),
    role: str(userObj.role, 'admin'),
    isActive: bool(userObj.isActive ?? userObj.is_active, true),
    createdAt: typeof (userObj.createdAt ?? userObj.created_at) === 'string'
      ? str(userObj.createdAt ?? userObj.created_at)
      : undefined,
  }
}

export function normalizeModel(raw: unknown): ModelConfig {
  const r = asRecord(raw)
  const params = asRecord(r.defaultParams ?? r.default_params)
  const resolvedHealth = str(
    r.healthStatus ?? r.health_status ?? r.status,
    'unknown'
  ) as ModelConfig['status']
  return {
    id: str(r.model_id ?? r.modelId ?? r.id),
    modelId: str(r.model_id ?? r.modelId ?? r.id),
    provider: str(r.provider, 'custom'),
    displayName: str(r.displayName ?? r.display_name ?? r.model_name ?? r.name ?? r.model_id ?? r.id),
    modelName: typeof (r.model_name ?? r.modelName) === 'string'
      ? str(r.model_name ?? r.modelName)
      : undefined,
    litellmModel: typeof (r.litellm_model ?? r.litellmModel) === 'string'
      ? str(r.litellm_model ?? r.litellmModel)
      : undefined,
    capabilities: Array.isArray(r.capabilities) ? (r.capabilities as ModelConfig['capabilities']) : [],
    defaultParams: {
      temperature: num(params.temperature, 0.7),
      maxTokens: num(params.maxTokens ?? params.max_tokens, 4096),
      topP: typeof params.topP === 'number' ? params.topP : undefined,
    },
    contextWindow: num(r.contextWindow ?? r.context_window, 0),
    supportsStreaming: bool(r.supportsStreaming ?? r.supports_streaming, true),
    supportsVision: bool(r.supportsVision ?? r.supports_vision, false),
    supportsStructuredOutput: bool(r.supportsStructuredOutput ?? r.supports_structured_output, false),
    metadataVerified: bool(r.metadataVerified ?? r.metadata_verified, false),
    costPer1kInput: num(r.costPer1kInput ?? r.cost_per_1k_input, 0),
    costPer1kOutput: num(r.costPer1kOutput ?? r.cost_per_1k_output, 0),
    isEnabled: bool(r.isEnabled ?? r.is_enabled ?? r.enabled, true),
    isLocal: bool(r.isLocal ?? r.is_local, false),
    apiBase: typeof (r.apiBase ?? r.api_base) === 'string' ? str(r.apiBase ?? r.api_base) : undefined,
    status: resolvedHealth,
    healthStatus: resolvedHealth,
    latencyMs: typeof (r.latencyMs ?? r.latency_ms ?? r.avg_latency_ms) === 'number'
      ? num(r.latencyMs ?? r.latency_ms ?? r.avg_latency_ms)
      : undefined,
    errorCount: typeof (r.errorCount ?? r.error_count) === 'number'
      ? num(r.errorCount ?? r.error_count)
      : 0,
    rateLimitRemaining: typeof (r.rateLimitRemaining ?? r.rate_limit_remaining) === 'number'
      ? num(r.rateLimitRemaining ?? r.rate_limit_remaining)
      : null,
    lastCheckedAt: typeof (r.lastCheckedAt ?? r.last_checked_at) === 'string'
      ? str(r.lastCheckedAt ?? r.last_checked_at)
      : null,
    lastError: typeof (r.lastError ?? r.last_error) === 'string'
      ? str(r.lastError ?? r.last_error)
      : null,
    tokensUsed: typeof (r.tokensUsed ?? r.tokens_used) === 'number'
      ? num(r.tokensUsed ?? r.tokens_used)
      : undefined,
  }
}

export function normalizeAgent(raw: unknown): AgentDefinition {
  const r = asRecord(raw)
  const personality = asRecord(r.personality)
  return {
    id: str(r.id),
    slug: typeof r.slug === 'string' ? r.slug : undefined,
    name: str(r.name, str(r.id)),
    description: str(r.description),
    systemPrompt: str(r.systemPrompt ?? r.system_prompt),
    defaultModelId: str(r.defaultModelId ?? r.default_model_id, 'claude-sonnet-4'),
    tools: Array.isArray(r.tools) ? (r.tools as string[]) : [],
    personality: {
      tone: (str(personality.tone, 'technical') as AgentDefinition['personality']['tone']),
      verbosity: (str(personality.verbosity, 'balanced') as AgentDefinition['personality']['verbosity']),
      creativity: num(personality.creativity, 0.5),
    },
    isEnabled: bool(r.isEnabled ?? r.is_enabled, true),
    status: (str(r.status, 'idle') as AgentDefinition['status']),
    currentTask: typeof (r.currentTask ?? r.current_task) === 'string'
      ? str(r.currentTask ?? r.current_task)
      : undefined,
    executionCount: num(r.executionCount ?? r.execution_count, 0),
  }
}

export function normalizeConversation(raw: unknown): Conversation {
  const r = asRecord(raw)
  return {
    id: str(r.id),
    workspaceId: typeof (r.workspaceId ?? r.workspace_id) === 'string' ? str(r.workspaceId ?? r.workspace_id) : undefined,
    projectId: typeof (r.projectId ?? r.project_id) === 'string' ? str(r.projectId ?? r.project_id) : undefined,
    title: str(r.title, 'New Conversation'),
    summary: typeof r.summary === 'string' ? r.summary : undefined,
    modelId: str(r.modelId ?? r.model_id, 'claude-sonnet-4'),
    agentId: typeof (r.agentId ?? r.agent_id) === 'string' ? str(r.agentId ?? r.agent_id) : undefined,
    messageCount: num(r.messageCount ?? r.message_count, 0),
    createdAt: str(r.createdAt ?? r.created_at, new Date().toISOString()),
    updatedAt: str(r.updatedAt ?? r.updated_at ?? r.createdAt ?? r.created_at, new Date().toISOString()),
  }
}

export function normalizeMessage(raw: unknown): Message {
  const r = asRecord(raw)
  const usage = r.tokenUsage ?? r.token_usage
  const u = usage && typeof usage === 'object' ? asRecord(usage) : undefined
  return {
    id: str(r.id ?? r.message_id),
    conversationId: str(r.conversationId ?? r.conversation_id),
    role: (str(r.role, 'assistant') as Message['role']),
    content: str(r.content),
    modelId: typeof (r.modelId ?? r.model_id) === 'string' ? str(r.modelId ?? r.model_id) : undefined,
    routedModelId: typeof (r.routedModelId ?? r.routed_model_id) === 'string'
      ? str(r.routedModelId ?? r.routed_model_id)
      : undefined,
    agentId: typeof (r.agentId ?? r.agent_id) === 'string' ? str(r.agentId ?? r.agent_id) : undefined,
    fallbackUsed: bool(r.fallbackUsed ?? r.fallback_used, false),
    routingReason: typeof (r.routingReason ?? r.routing_reason) === 'string'
      ? str(r.routingReason ?? r.routing_reason)
      : undefined,
    providerStatus: typeof (r.providerStatus ?? r.provider_status) === 'string'
      ? str(r.providerStatus ?? r.provider_status)
      : undefined,
    costUsd: typeof (r.costUsd ?? r.cost_usd) === 'number' ? num(r.costUsd ?? r.cost_usd) : undefined,
    tokenUsage: u
      ? {
          promptTokens: num(u.promptTokens ?? u.prompt_tokens, 0),
          completionTokens: num(u.completionTokens ?? u.completion_tokens, 0),
          totalTokens: num(u.totalTokens ?? u.total_tokens, 0),
          cost: typeof u.cost === 'number' ? u.cost : undefined,
        }
      : undefined,
    latencyMs: typeof (r.latencyMs ?? r.latency_ms) === 'number' ? num(r.latencyMs ?? r.latency_ms) : undefined,
    createdAt: str(r.createdAt ?? r.created_at, new Date().toISOString()),
  }
}

export function normalizeProject(raw: unknown): Project {
  const r = asRecord(raw)
  return {
    id: str(r.id),
    workspaceId: str(r.workspaceId ?? r.workspace_id, 'default'),
    name: str(r.name),
    description: typeof r.description === 'string' ? r.description : undefined,
    status: (str(r.status, 'active') as Project['status']),
    repositoryUrl: typeof (r.repositoryUrl ?? r.repository_url) === 'string'
      ? str(r.repositoryUrl ?? r.repository_url)
      : undefined,
    taskCount: num(r.taskCount ?? r.task_count, 0),
    createdAt: str(r.createdAt ?? r.created_at, new Date().toISOString()),
  }
}

export function normalizeTask(raw: unknown): Task {
  const r = asRecord(raw)
  return {
    id: str(r.id),
    projectId: str(r.projectId ?? r.project_id),
    title: str(r.title),
    description: typeof r.description === 'string' ? r.description : undefined,
    status: (str(r.status, 'todo') as TaskStatus),
    priority: (str(r.priority, 'medium') as TaskPriority),
    assigneeType: (r.assigneeType ?? r.assignee_type) as Task['assigneeType'],
    assigneeId: typeof (r.assigneeId ?? r.assignee_id) === 'string'
      ? str(r.assigneeId ?? r.assignee_id)
      : undefined,
    parentTaskId: typeof (r.parentTaskId ?? r.parent_task_id) === 'string'
      ? str(r.parentTaskId ?? r.parent_task_id)
      : undefined,
    labels: Array.isArray(r.labels) ? (r.labels as string[]) : [],
    dueDate: typeof (r.dueDate ?? r.due_date) === 'string' ? str(r.dueDate ?? r.due_date) : undefined,
    sortOrder: num(r.sortOrder ?? r.sort_order, 0),
    createdAt: str(r.createdAt ?? r.created_at, new Date().toISOString()),
    completedAt: typeof (r.completedAt ?? r.completed_at) === 'string'
      ? str(r.completedAt ?? r.completed_at)
      : undefined,
  }
}

export function normalizeOrchestrationRun(raw: unknown): OrchestrationRun {
  const r = asRecord(raw)
  return {
    threadId: str(r.thread_id ?? r.threadId),
    requestId: str(r.request_id ?? r.requestId),
    source: str(r.source, 'chat'),
    userRequest: str(r.user_request ?? r.userRequest),
    intent: str(r.intent, 'CHAT'),
    workflowType: str(r.workflow_type ?? r.workflowType, 'conversational'),
    activeNode: str(r.active_node ?? r.activeNode, 'request_intake'),
    currentAgent: typeof (r.current_agent ?? r.currentAgent) === 'string'
      ? str(r.current_agent ?? r.currentAgent)
      : null,
    delegationReason: str(r.delegation_reason ?? r.delegationReason),
    assignedAgents: Array.isArray(r.assigned_agents ?? r.assignedAgents)
      ? ((r.assigned_agents ?? r.assignedAgents) as string[])
      : [],
    approvalRequired: bool(r.approval_required ?? r.approvalRequired, false),
    approvalStatus: str(r.approval_status ?? r.approvalStatus, 'not_required'),
    approvalId: typeof (r.approval_id ?? r.approvalId) === 'string'
      ? str(r.approval_id ?? r.approvalId)
      : null,
    clarificationRequired: bool(r.clarification_required ?? r.clarificationRequired, false),
    clarificationQuestion: typeof (r.clarification_question ?? r.clarificationQuestion) === 'string'
      ? str(r.clarification_question ?? r.clarificationQuestion)
      : null,
    pendingInterrupt: (r.pending_interrupt ?? r.pendingInterrupt) && typeof (r.pending_interrupt ?? r.pendingInterrupt) === 'object'
      ? asRecord(r.pending_interrupt ?? r.pendingInterrupt)
      : null,
    executionPlan: r.execution_plan && typeof r.execution_plan === 'object'
      ? asRecord(r.execution_plan)
      : r.executionPlan && typeof r.executionPlan === 'object'
        ? asRecord(r.executionPlan)
        : {},
    completedTasks: Array.isArray(r.completed_tasks ?? r.completedTasks)
      ? ((r.completed_tasks ?? r.completedTasks) as Record<string, unknown>[])
      : [],
    failedTasks: Array.isArray(r.failed_tasks ?? r.failedTasks)
      ? ((r.failed_tasks ?? r.failedTasks) as Record<string, unknown>[])
      : [],
    toolInvocations: Array.isArray(r.tool_invocations ?? r.toolInvocations)
      ? ((r.tool_invocations ?? r.toolInvocations) as Record<string, unknown>[])
      : [],
    evaluation: r.evaluation && typeof r.evaluation === 'object' ? asRecord(r.evaluation) : {},
    nodeHistory: Array.isArray(r.node_history ?? r.nodeHistory)
      ? ((r.node_history ?? r.nodeHistory) as Record<string, unknown>[])
      : [],
    loopIteration: num(r.loop_iteration ?? r.loopIteration, 0),
    maxIterations: num(r.max_iterations ?? r.maxIterations, 3),
    tokensUsed: num(r.tokens_used ?? r.tokensUsed, 0),
    costUsd: num(r.cost_usd ?? r.costUsd, 0),
    error: typeof r.error === 'string' ? r.error : null,
    status: str(r.status, 'running'),
    finalResponse: str(r.final_response ?? r.finalResponse),
    engine: str(r.engine, 'langgraph'),
    startedAt: typeof (r.started_at ?? r.startedAt) === 'string'
      ? str(r.started_at ?? r.startedAt)
      : null,
    completedAt: typeof (r.completed_at ?? r.completedAt) === 'string'
      ? str(r.completed_at ?? r.completedAt)
      : null,
  }
}

export function normalizeOrchestrationCheckpoint(raw: unknown): OrchestrationCheckpoint {
  const r = asRecord(raw)
  return {
    checkpointId: str(r.checkpoint_id ?? r.checkpointId),
    threadId: str(r.thread_id ?? r.threadId),
    parentCheckpointId: typeof (r.parent_checkpoint_id ?? r.parentCheckpointId) === 'string'
      ? str(r.parent_checkpoint_id ?? r.parentCheckpointId)
      : null,
    nodeName: str(r.node_name ?? r.nodeName),
    stepNumber: num(r.step_number ?? r.stepNumber, 0),
    interruptType: typeof (r.interrupt_type ?? r.interruptType) === 'string'
      ? str(r.interrupt_type ?? r.interruptType)
      : null,
    interruptPayload: (r.interrupt_payload ?? r.interruptPayload) && typeof (r.interrupt_payload ?? r.interruptPayload) === 'object'
      ? asRecord(r.interrupt_payload ?? r.interruptPayload)
      : null,
    status: str(r.status, 'saved'),
    createdAt: str(r.created_at ?? r.createdAt, new Date().toISOString()),
  }
}

export function normalizeMetrics(raw: unknown): SystemMetrics {
  const r = asRecord(raw)
  const m = r.metrics && typeof r.metrics === 'object' ? asRecord(r.metrics) : r
  return {
    cpuPercent: num(m.cpuPercent ?? m.cpu_percent, 0),
    memoryPercent: num(m.memoryPercent ?? m.memory_percent, 0),
    gpuPercent: typeof (m.gpuPercent ?? m.gpu_percent) === 'number' ? num(m.gpuPercent ?? m.gpu_percent) : undefined,
    vramPercent: typeof (m.vramPercent ?? m.vram_percent) === 'number' ? num(m.vramPercent ?? m.vram_percent) : undefined,
    activeAgents: num(m.activeAgents ?? m.active_agents, 0),
    totalTokensToday: num(m.totalTokensToday ?? m.total_tokens_today, 0),
    totalCostToday: num(m.totalCostToday ?? m.total_cost_today, 0),
    requestsToday: num(m.requestsToday ?? m.requests_today, 0),
    avgLatencyMs: num(m.avgLatencyMs ?? m.avg_latency_ms, 0),
    memoryCount: num(m.memoryCount ?? m.memory_count, 0),
  }
}

export function normalizeBudget(raw: unknown): BudgetRecord {
  const r = asRecord(raw)
  return {
    id: str(r.id),
    scopeType: (str(r.scope_type ?? r.scopeType, 'global') as BudgetScope),
    scopeId: str(r.scope_id ?? r.scopeId, 'global'),
    limitUsd: num(r.limit_usd ?? r.limitUsd, 0),
    spentUsd: num(r.spent_usd ?? r.spentUsd, 0),
    remainingUsd: typeof (r.remaining_usd ?? r.remainingUsd) === 'number'
      ? num(r.remaining_usd ?? r.remainingUsd)
      : undefined,
    utilizationPercent: typeof (r.utilization_percent ?? r.utilizationPercent) === 'number'
      ? num(r.utilization_percent ?? r.utilizationPercent)
      : undefined,
    period: (str(r.period, 'daily') as BudgetPeriod),
    hardLimit: bool(r.hard_limit ?? r.hardLimit, true),
    periodStart: typeof (r.period_start ?? r.periodStart) === 'string'
      ? str(r.period_start ?? r.periodStart)
      : undefined,
    status: str(r.status, 'active'),
    createdAt: typeof (r.created_at ?? r.createdAt) === 'string' ? str(r.created_at ?? r.createdAt) : undefined,
    updatedAt: typeof (r.updated_at ?? r.updatedAt) === 'string' ? str(r.updated_at ?? r.updatedAt) : undefined,
  }
}

export function normalizeBenchmark(raw: unknown): BenchmarkResult {
  const r = asRecord(raw)
  return {
    id: str(r.id ?? `${str(r.model_id)}-${str(r.category)}-${crypto.randomUUID()}`),
    modelId: str(r.model_id ?? r.modelId),
    suiteName: str(r.suite_name ?? r.suiteName, 'default'),
    category: (str(r.category, 'coding') as BenchmarkCategory),
    score: num(r.score, 0),
    passedCases: num(r.passed_cases ?? r.passedCases, 0),
    totalCases: num(r.total_cases ?? r.totalCases, 0),
    avgLatencyMs: num(r.avg_latency_ms ?? r.avgLatencyMs, 0),
    totalCostUsd: num(r.total_cost_usd ?? r.totalCostUsd, 0),
    details: asRecord(r.details),
    status: typeof r.status === 'string' ? r.status : undefined,
    createdAt: typeof (r.created_at ?? r.createdAt) === 'string'
      ? str(r.created_at ?? r.createdAt)
      : undefined,
  }
}

export function normalizeMemorySource(raw: unknown): MemorySource {
  const r = asRecord(raw)
  return {
    id: str(r.id),
    memoryId: str(r.memoryId ?? r.memory_id),
    sourceType: str(r.sourceType ?? r.source_type, 'user'),
    sourceId:
      typeof (r.sourceId ?? r.source_id) === 'string'
        ? str(r.sourceId ?? r.source_id)
        : undefined,
    title: typeof r.title === 'string' ? r.title : undefined,
    excerpt: typeof r.excerpt === 'string' ? r.excerpt : undefined,
    occurredAt:
      typeof (r.occurredAt ?? r.occurred_at) === 'string'
        ? str(r.occurredAt ?? r.occurred_at)
        : undefined,
    metadata: asRecord(r.metadata),
    createdAt:
      typeof (r.createdAt ?? r.created_at) === 'string'
        ? str(r.createdAt ?? r.created_at)
        : undefined,
  }
}

export function normalizeMemoryRelationship(raw: unknown): MemoryRelationship {
  const r = asRecord(raw)
  return {
    id: str(r.id),
    sourceMemoryId: str(r.sourceMemoryId ?? r.source_memory_id),
    targetMemoryId: str(r.targetMemoryId ?? r.target_memory_id),
    relationshipType: str(r.relationshipType ?? r.relationship_type, 'related_to'),
    confidence: num(r.confidence, 0.5),
    rationale: typeof r.rationale === 'string' ? r.rationale : undefined,
    status: str(r.status, 'active'),
    metadata: asRecord(r.metadata),
  }
}

export function normalizeMemoryAccessLog(raw: unknown): MemoryAccessLog {
  const r = asRecord(raw)
  return {
    id: str(r.id),
    memoryId: str(r.memoryId ?? r.memory_id),
    accessType: str(r.accessType ?? r.access_type, 'retrieve'),
    query: typeof r.query === 'string' ? r.query : undefined,
    score: typeof r.score === 'number' ? r.score : undefined,
    accessedAt:
      typeof (r.accessedAt ?? r.accessed_at) === 'string'
        ? str(r.accessedAt ?? r.accessed_at)
        : undefined,
  }
}

export function normalizeMemory(raw: unknown): Memory {
  const r = asRecord(raw)
  const rawSources = r.sources
  const rawRelationships = r.relationships
  const rawLogs = r.accessLogs ?? r.access_logs
  return {
    id: str(r.id),
    workspaceId: typeof (r.workspaceId ?? r.workspace_id) === 'string' ? str(r.workspaceId ?? r.workspace_id) : undefined,
    type: (str(r.type ?? r.memory_type, 'semantic') as MemoryType),
    content: str(r.content),
    summary: typeof r.summary === 'string' ? r.summary : undefined,
    title: typeof r.title === 'string' ? r.title : undefined,
    excerpt: typeof r.excerpt === 'string' ? r.excerpt : undefined,
    sourceType: str(r.sourceType ?? r.source_type, 'user'),
    sourceId: typeof (r.sourceId ?? r.source_id) === 'string' ? str(r.sourceId ?? r.source_id) : undefined,
    projectId:
      typeof (r.projectId ?? r.project_id) === 'string'
        ? str(r.projectId ?? r.project_id)
        : undefined,
    scope: str(r.scope, 'personal'),
    status: str(r.status, 'active'),
    approvalStatus: str(r.approvalStatus ?? r.approval_status, 'approved'),
    importance: num(r.importance, 0.5),
    confidence: num(r.confidence, 0.8),
    accessCount: num(r.accessCount ?? r.access_count, 0),
    lastAccessedAt: typeof (r.lastAccessedAt ?? r.last_accessed_at) === 'string'
      ? str(r.lastAccessedAt ?? r.last_accessed_at)
      : undefined,
    expirationAt:
      typeof (r.expirationAt ?? r.expiration_at) === 'string'
        ? str(r.expirationAt ?? r.expiration_at)
        : undefined,
    tags: Array.isArray(r.tags) ? (r.tags as string[]) : [],
    metadata: asRecord(r.metadata),
    structuredData: asRecord(r.structuredData ?? r.structured_data),
    sourcesCount: num(r.sourcesCount ?? r.sources_count, 0),
    score: typeof r.score === 'number' ? r.score : undefined,
    semanticScore:
      typeof (r.semanticScore ?? r.semantic_score) === 'number'
        ? num(r.semanticScore ?? r.semantic_score)
        : undefined,
    keywordScore:
      typeof (r.keywordScore ?? r.keyword_score) === 'number'
        ? num(r.keywordScore ?? r.keyword_score)
        : undefined,
    matchedTerms: Array.isArray(r.matchedTerms ?? r.matched_terms)
      ? ((r.matchedTerms ?? r.matched_terms) as string[])
      : undefined,
    reason: typeof r.reason === 'string' ? r.reason : undefined,
    sources: Array.isArray(rawSources) ? rawSources.map(normalizeMemorySource) : undefined,
    relationships: Array.isArray(rawRelationships)
      ? rawRelationships.map(normalizeMemoryRelationship)
      : undefined,
    accessLogs: Array.isArray(rawLogs) ? rawLogs.map(normalizeMemoryAccessLog) : undefined,
    createdAt: str(r.createdAt ?? r.created_at, new Date().toISOString()),
    updatedAt: str(r.updatedAt ?? r.updated_at ?? r.createdAt ?? r.created_at, new Date().toISOString()),
  }
}

export function normalizeMemorySettings(raw: unknown): MemorySettings {
  const r = asRecord(raw)
  const types = r.autoCaptureTypes ?? r.auto_capture_types
  return {
    autoCaptureEnabled: bool(r.autoCaptureEnabled ?? r.auto_capture_enabled, true),
    approvalRequired: bool(r.approvalRequired ?? r.approval_required, true),
    approvalImportanceThreshold: num(
      r.approvalImportanceThreshold ?? r.approval_importance_threshold,
      0.6
    ),
    autoCaptureTypes: Array.isArray(types) ? (types as string[]) : [],
    minConfidence: num(r.minConfidence ?? r.min_confidence, 0.6),
    maxMemoriesPerExtraction: num(
      r.maxMemoriesPerExtraction ?? r.max_memories_per_extraction,
      5
    ),
    retentionDays:
      typeof (r.retentionDays ?? r.retention_days) === 'number'
        ? num(r.retentionDays ?? r.retention_days)
        : null,
    consolidationEnabled: bool(r.consolidationEnabled ?? r.consolidation_enabled, true),
    duplicateThreshold: num(r.duplicateThreshold ?? r.duplicate_threshold, 0.92),
    contradictionThreshold: num(r.contradictionThreshold ?? r.contradiction_threshold, 0.55),
    contradictionImportanceThreshold: num(
      r.contradictionImportanceThreshold ?? r.contradiction_importance_threshold,
      0.5
    ),
  }
}

export function normalizeMemoryContradiction(raw: unknown): MemoryContradiction {
  const r = asRecord(raw)
  return {
    relationshipId: str(r.relationshipId ?? r.relationship_id),
    sourceMemoryId: str(r.sourceMemoryId ?? r.source_memory_id),
    targetMemoryId: str(r.targetMemoryId ?? r.target_memory_id),
    sourceContent: str(r.sourceContent ?? r.source_content),
    targetContent: str(r.targetContent ?? r.target_content),
    sourceType: str(r.sourceType ?? r.source_type, 'semantic'),
    targetType: str(r.targetType ?? r.target_type, 'semantic'),
    score: num(r.score, 0),
    rationale: typeof r.rationale === 'string' ? r.rationale : undefined,
    requiresUserResolution: bool(r.requiresUserResolution ?? r.requires_user_resolution, false),
    status: str(r.status, 'active'),
  }
}

export function normalizeMemoryConsolidationReport(
  raw: unknown
): MemoryConsolidationReport {
  const r = asRecord(raw)
  const rawDuplicates = r.duplicatesFound ?? r.duplicates_found
  const rawMerged = r.mergedIds ?? r.merged_ids
  const rawContradictions = r.contradictions
  const rawRelationships = r.relationshipsCreated ?? r.relationships_created
  const rawOutdated = r.outdatedIds ?? r.outdated_ids
  return {
    applied: bool(r.applied, true),
    duplicatesFound: Array.isArray(rawDuplicates)
      ? (rawDuplicates as Array<Record<string, unknown>>)
      : [],
    mergedIds: Array.isArray(rawMerged) ? (rawMerged as string[]) : [],
    contradictions: Array.isArray(rawContradictions)
      ? rawContradictions.map(normalizeMemoryContradiction)
      : [],
    relationshipsCreated: Array.isArray(rawRelationships)
      ? (rawRelationships as Array<Record<string, unknown>>)
      : [],
    outdatedIds: Array.isArray(rawOutdated) ? (rawOutdated as string[]) : [],
  }
}

export interface MemoryListFilters {
  type?: MemoryType
  projectId?: string
  scope?: string
  statuses?: string[]
  tags?: string[]
  limit?: number
  offset?: number
}

export interface MemorySearchOptions {
  type?: MemoryType | string
  projectId?: string
  scope?: string
  tags?: string[]
  statuses?: string[]
  limit?: number
  offset?: number
  minScore?: number
  includePending?: boolean
  recordAccess?: boolean
}

export interface MemoryUpdatePayload {
  content?: string
  type?: MemoryType
  tags?: string[]
  projectId?: string | null
  scope?: string
  sourceType?: string
  sourceId?: string | null
  importance?: number
  confidence?: number
  summary?: string
  structuredData?: Record<string, unknown>
  metadata?: Record<string, unknown>
  status?: string
  approvalStatus?: string
  expirationAt?: string | null
}

export interface MemorySettingsUpdatePayload {
  autoCaptureEnabled?: boolean
  approvalRequired?: boolean
  approvalImportanceThreshold?: number
  autoCaptureTypes?: string[]
  minConfidence?: number
  maxMemoriesPerExtraction?: number
  retentionDays?: number | null
  consolidationEnabled?: boolean
  duplicateThreshold?: number
  contradictionThreshold?: number
  contradictionImportanceThreshold?: number
}

export function normalizeTerminalSession(raw: unknown): TerminalSession {
  const r = asRecord(raw)
  return {
    sessionId: str(r.session_id ?? r.sessionId ?? r.id),
    projectId: str(r.project_id ?? r.projectId, 'default'),
    status: str(r.status, 'active'),
    sandboxId:
      typeof (r.sandbox_id ?? r.sandboxId) === 'string'
        ? str(r.sandbox_id ?? r.sandboxId)
        : null,
    wsUrl: typeof (r.ws_url ?? r.wsUrl) === 'string' ? str(r.ws_url ?? r.wsUrl) : undefined,
    workdir: typeof r.workdir === 'string' ? r.workdir : undefined,
    rootless: typeof r.rootless === 'boolean' ? r.rootless : undefined,
    createdAt:
      typeof (r.created_at ?? r.createdAt) === 'string'
        ? str(r.created_at ?? r.createdAt)
        : undefined,
    expiresAt:
      typeof (r.expires_at ?? r.expiresAt) === 'string'
        ? str(r.expires_at ?? r.expiresAt)
        : undefined,
  }
}

export function normalizeToolDefinition(raw: unknown): ToolDefinition {
  const r = asRecord(raw)
  const errPolicy = asRecord(r.error_handling ?? r.errorHandling)
  const approvalPolicy = asRecord(r.approval_requirements ?? r.approvalRequirements)
  const rawActionPerms = asRecord(r.action_permissions ?? r.actionPermissions)
  const actionPermissions: Record<string, ToolPermissionLevel> = {}
  for (const [k, v] of Object.entries(rawActionPerms)) {
    if (typeof v === 'string') {
      actionPermissions[k] = v as ToolPermissionLevel
    }
  }
  return {
    identifier: str(r.identifier ?? r.id ?? r.name),
    description: str(r.description),
    inputSchema: asRecord(r.input_schema ?? r.inputSchema),
    outputSchema: asRecord(r.output_schema ?? r.outputSchema),
    permissionRequirements: str(
      r.permission_requirements ?? r.permissionRequirements,
      'read'
    ) as ToolPermissionLevel,
    actionPermissions: Object.keys(actionPermissions).length > 0 ? actionPermissions : undefined,
    executionEnvironment: str(
      r.execution_environment ?? r.executionEnvironment,
      'workspace_jailed'
    ),
    timeoutSeconds: num(r.timeout_seconds ?? r.timeoutSeconds, 30),
    errorHandling: {
      retryable: bool(errPolicy.retryable, false),
      maxRetries: num(errPolicy.max_retries ?? errPolicy.maxRetries, 0),
      failClosed: bool(errPolicy.fail_closed ?? errPolicy.failClosed, true),
      errorCodes: Array.isArray(errPolicy.error_codes ?? errPolicy.errorCodes)
        ? ((errPolicy.error_codes ?? errPolicy.errorCodes) as string[])
        : [],
    },
    approvalRequirements: {
      requiresApproval: bool(
        approvalPolicy.requires_approval ?? approvalPolicy.requiresApproval,
        false
      ),
      approvalActions: Array.isArray(
        approvalPolicy.approval_actions ?? approvalPolicy.approvalActions
      )
        ? ((approvalPolicy.approval_actions ?? approvalPolicy.approvalActions) as string[])
        : [],
      reasonTemplate: str(
        approvalPolicy.reason_template ?? approvalPolicy.reasonTemplate,
        ''
      ),
    },
  }
}

export function normalizeToolExecution(raw: unknown): ToolExecutionRecord {
  const r = asRecord(raw)
  return {
    invocationId: str(r.invocation_id ?? r.invocationId ?? r.id),
    callingAgent: str(r.calling_agent ?? r.callingAgent ?? r.agent_id ?? r.agentId, 'unknown'),
    toolId: str(r.tool_id ?? r.toolId),
    action: str(r.action),
    sanitizedInput: asRecord(r.sanitized_input ?? r.sanitizedInput),
    startedAt:
      typeof (r.started_at ?? r.startedAt) === 'string'
        ? str(r.started_at ?? r.startedAt)
        : null,
    endedAt:
      typeof (r.ended_at ?? r.endedAt ?? r.completed_at ?? r.completedAt) === 'string'
        ? str(r.ended_at ?? r.endedAt ?? r.completed_at ?? r.completedAt)
        : null,
    durationMs:
      typeof (r.duration_ms ?? r.durationMs) === 'number'
        ? num(r.duration_ms ?? r.durationMs)
        : null,
    outputReference:
      typeof (r.output_reference ?? r.outputReference) === 'string'
        ? str(r.output_reference ?? r.outputReference)
        : null,
    outputSummary: r.output_summary ?? r.outputSummary ?? null,
    exitCode:
      typeof (r.exit_code ?? r.exitCode) === 'number'
        ? num(r.exit_code ?? r.exitCode)
        : null,
    error:
      typeof (r.error ?? r.error_message ?? r.errorMessage) === 'string'
        ? str(r.error ?? r.error_message ?? r.errorMessage)
        : null,
    permissionLevel: str(r.permission_level ?? r.permissionLevel, 'read'),
    permissionDecision: str(r.permission_decision ?? r.permissionDecision, 'allow'),
    approvalId:
      typeof (r.approval_id ?? r.approvalId) === 'string'
        ? str(r.approval_id ?? r.approvalId)
        : null,
    status: str(r.status, 'completed'),
  }
}

export function buildTerminalWsUrl(
  sessionId: string,
  params?: {
    projectId?: string
    cols?: number
    rows?: number
    interactive?: boolean
    wsUrl?: string
  }
): string {
  const resolveWsBase = (): string => {
    if (API_BASE_URL.startsWith('http://') || API_BASE_URL.startsWith('https://')) {
      return API_BASE_URL.replace(/^http/, 'ws')
    }
    if (typeof window !== 'undefined') {
      const wsOrigin = window.location.origin.replace(/^http/, 'ws')
      return `${wsOrigin}${API_BASE_URL.startsWith('/') ? '' : '/'}${API_BASE_URL}`
    }
    return `ws://localhost:8000${API_BASE_URL.startsWith('/') ? '' : '/'}${API_BASE_URL}`
  }

  const wsBase = resolveWsBase().replace(/\/+$/, '')
  let targetUrl: string

  if (params?.wsUrl) {
    if (params.wsUrl.startsWith('ws://') || params.wsUrl.startsWith('wss://')) {
      targetUrl = params.wsUrl
    } else if (params.wsUrl.startsWith('/api/v1')) {
      const origin = wsBase.replace(/\/api\/v1$/, '')
      targetUrl = `${origin}${params.wsUrl}`
    } else {
      const path = params.wsUrl.startsWith('/') ? params.wsUrl : `/${params.wsUrl}`
      targetUrl = `${wsBase}${path}`
    }
  } else {
    targetUrl = `${wsBase}/terminal/ws/${encodeURIComponent(sessionId)}`
  }

  const query = new URLSearchParams()
  if (params?.projectId) query.set('project_id', params.projectId)
  if (typeof params?.cols === 'number') query.set('cols', String(params.cols))
  if (typeof params?.rows === 'number') query.set('rows', String(params.rows))
  if (typeof params?.interactive === 'boolean') {
    query.set('interactive', params.interactive ? 'true' : 'false')
  }

  const qs = query.toString()
  if (!qs) return targetUrl
  return targetUrl.includes('?') ? `${targetUrl}&${qs}` : `${targetUrl}?${qs}`
}

// ── Domain API Clients ────────────────────────────────────────

export const api = {
  auth: {
    login: async (credentials: LoginCredentials): Promise<AuthUser> => {
      const data = await fetchApi<unknown>('/auth/login', {
        method: 'POST',
        body: JSON.stringify(credentials),
        skipAuthRedirect: true,
      })
      return normalizeAuthUser(data)
    },
    logout: async (): Promise<void> => {
      await fetchApi('/auth/logout', {
        method: 'POST',
        skipAuthRedirect: true,
      })
    },
    me: async (): Promise<AuthUser> => {
      const data = await fetchApi<unknown>('/auth/me', {
        skipAuthRedirect: true,
      })
      return normalizeAuthUser(data)
    },
  },

  chat: {
    listConversations: async (): Promise<Conversation[]> => {
      const data = await fetchApi<unknown>('/chat/conversations')
      return asArray(data, normalizeConversation)
    },
    getConversations: async (): Promise<Conversation[]> => {
      const data = await fetchApi<unknown>('/chat/conversations')
      return asArray(data, normalizeConversation)
    },
    getConversation: async (
      conversationId: string
    ): Promise<{ conversation?: Conversation; messages: Message[] }> => {
      const data = await fetchApi<unknown>(`/chat/conversations/${conversationId}`)
      const r = asRecord(data)
      return {
        conversation: r.id ? normalizeConversation(r) : undefined,
        messages: asArray(r.messages ?? [], normalizeMessage),
      }
    },
    deleteConversation: async (conversationId: string): Promise<void> => {
      await fetchApi(`/chat/conversations/${conversationId}`, {
        method: 'DELETE',
      })
    },
    sendMessage: async (
      message: string,
      modelId: string,
      conversationId?: string,
      agentId?: string
    ): Promise<{
      conversationId: string
      message: Message
    }> => {
      const data = await fetchApi<unknown>('/chat/completions', {
        method: 'POST',
        body: JSON.stringify({
          message,
          model_id: modelId,
          conversation_id: conversationId,
          agent_id: agentId,
        }),
      })
      const r = asRecord(data)
      const convId = str(r.conversation_id ?? r.conversationId ?? conversationId)
      const msg: Message = r.message
        ? normalizeMessage(r.message)
        : normalizeMessage({
            id: r.message_id ?? r.id ?? crypto.randomUUID(),
            conversation_id: convId,
            role: 'assistant',
            content: r.content,
            model_id: r.model_id ?? modelId,
            routed_model_id: r.routed_model_id,
            fallback_used: r.fallback_used,
            routing_reason: r.routing_reason,
            provider_status: r.provider_status,
            cost_usd: r.cost_usd,
            token_usage: r.token_usage,
            created_at: r.created_at ?? new Date().toISOString(),
          })
      return {
        conversationId: convId,
        message: msg,
      }
    },
    streamMessage: (
      payload: {
        message: string
        modelId: string
        conversationId?: string
        agentId?: string
      },
      callbacks: StreamCallbacks & { signal?: AbortSignal }
    ) =>
      streamApi('/chat/completions', {
        method: 'POST',
        body: JSON.stringify({
          message: payload.message,
          model_id: payload.modelId,
          conversation_id: payload.conversationId,
          agent_id: payload.agentId,
          stream: true,
        }),
        signal: callbacks.signal,
        onEvent: callbacks.onEvent,
        onError: callbacks.onError,
        onComplete: callbacks.onComplete,
      }),
  },

  models: {
    list: async (): Promise<ModelConfig[]> => {
      const data = await fetchApi<unknown>('/models')
      return asArray(data, normalizeModel)
    },
    discover: async (): Promise<ModelConfig[]> => {
      const data = await fetchApi<unknown>('/models/discover', { method: 'POST' })
      const r = asRecord(data)
      if (Array.isArray(r.models)) return r.models.map(normalizeModel)
      return asArray(data, normalizeModel)
    },
    healthCheck: async (): Promise<ModelConfig[]> => {
      const data = await fetchApi<unknown>('/models/health-check', { method: 'POST' })
      return asArray(data, normalizeModel)
    },
    getStatus: async (modelId: string): Promise<ModelConfig> => {
      const data = await fetchApi<unknown>(`/models/${modelId}/status`)
      return normalizeModel(data)
    },
    test: async (
      modelId: string
    ): Promise<{ modelId: string; status: string; latencyMs?: number; errorCount?: number; error?: string }> => {
      const data = await fetchApi<unknown>(`/models/${modelId}/test`, {
        method: 'POST',
      })
      const r = asRecord(data)
      return {
        modelId: str(r.model_id ?? r.modelId ?? modelId),
        status: str(r.health_status ?? r.status, 'unknown'),
        latencyMs: typeof (r.latency_ms ?? r.latencyMs) === 'number'
          ? num(r.latency_ms ?? r.latencyMs)
          : undefined,
        errorCount: typeof (r.error_count ?? r.errorCount) === 'number'
          ? num(r.error_count ?? r.errorCount)
          : undefined,
        error: typeof (r.last_error ?? r.error) === 'string'
          ? str(r.last_error ?? r.error)
          : undefined,
      }
    },
    route: async (payload: RoutingRequest): Promise<RoutingDecision> => {
      const data = await fetchApi<unknown>('/models/route', {
        method: 'POST',
        body: JSON.stringify({
          prompt: payload.prompt,
          required_capabilities: payload.requiredCapabilities,
          min_context_window: payload.minContextWindow,
          max_cost_usd: payload.maxCostUsd,
          preferred_model_id: payload.preferredModelId,
          agent_id: payload.scopeType === 'agent' ? payload.scopeId : undefined,
          project_id: payload.scopeType === 'project' ? payload.scopeId : undefined,
          workflow_id: payload.scopeType === 'workflow' ? payload.scopeId : undefined,
        }),
      })
      const r = asRecord(data)
      return {
        selectedModel: str(r.selected_model ?? r.selectedModel),
        fallbackChain: Array.isArray(r.fallback_chain ?? r.fallbackChain)
          ? ((r.fallback_chain ?? r.fallbackChain) as string[])
          : [],
        taskType: str(r.task_type ?? r.taskType, 'general'),
        reason: str(r.reason),
        estimatedCostUsd: num(r.estimated_cost_usd ?? r.estimatedCostUsd, 0),
      }
    },
    getUsage: async (): Promise<UsageMetricItem[]> => {
      const data = await fetchApi<unknown>('/models/usage')
      const r = asRecord(data)
      const list = Array.isArray(r.by_model) ? r.by_model : data
      return asArray(list, (item) => {
        const row = asRecord(item)
        return {
          modelId: str(row.model_id ?? row.modelId, 'unknown'),
          runs: num(row.requests ?? row.runs, 0),
          tokensUsed: num(row.total_tokens ?? row.tokens_used ?? row.tokensUsed, 0),
          costUsd: num(row.cost_usd ?? row.costUsd, 0),
        }
      })
    },
    listBenchmarks: async (modelId?: string): Promise<BenchmarkResult[]> => {
      const query = modelId ? `?model_id=${encodeURIComponent(modelId)}` : ''
      const data = await fetchApi<unknown>(`/models/benchmarks${query}`)
      const r = asRecord(data)
      if (Array.isArray(r.results)) return r.results.map(normalizeBenchmark)
      if (Array.isArray(r.benchmarks)) return r.benchmarks.map(normalizeBenchmark)
      return asArray(data, normalizeBenchmark)
    },
    runBenchmarks: async (payload: {
      modelId: string
      suiteName?: string
      categories?: BenchmarkCategory[]
    }): Promise<BenchmarkResult[]> => {
      const data = await fetchApi<unknown>('/models/benchmarks/run', {
        method: 'POST',
        body: JSON.stringify({
          model_id: payload.modelId,
          suite_name: payload.suiteName,
          categories: payload.categories,
        }),
      })
      const r = asRecord(data)
      if (Array.isArray(r.records) && r.records.length > 0) {
        return r.records.map(normalizeBenchmark)
      }
      if (Array.isArray(r.categories)) {
        return r.categories.map((cat) =>
          normalizeBenchmark({
            ...(typeof cat === 'object' && cat ? cat : {}),
            model_id: r.model_id ?? payload.modelId,
            suite_name: r.suite_name ?? payload.suiteName ?? 'default',
          })
        )
      }
      return asArray(data, normalizeBenchmark)
    },
  },

  budgets: {
    list: async (scopeType?: BudgetScope): Promise<BudgetRecord[]> => {
      const query = scopeType ? `?scope_type=${encodeURIComponent(scopeType)}` : ''
      const data = await fetchApi<unknown>(`/budgets${query}`)
      const r = asRecord(data)
      if (Array.isArray(r.budgets)) return r.budgets.map(normalizeBudget)
      return asArray(data, normalizeBudget)
    },
    create: async (payload: {
      scopeType: BudgetScope
      scopeId?: string
      limitUsd: number
      period?: BudgetPeriod
      hardLimit?: boolean
    }): Promise<BudgetRecord> => {
      const data = await fetchApi<unknown>('/budgets', {
        method: 'POST',
        body: JSON.stringify({
          scope_type: payload.scopeType,
          scope_id: payload.scopeId ?? 'global',
          limit_usd: payload.limitUsd,
          period: payload.period ?? 'daily',
          hard_limit: payload.hardLimit ?? true,
        }),
      })
      return normalizeBudget(data)
    },
    update: async (
      budgetId: string,
      payload: Partial<{
        limitUsd: number
        spentUsd: number
        period: BudgetPeriod
        hardLimit: boolean
        status: string
      }>
    ): Promise<BudgetRecord> => {
      const data = await fetchApi<unknown>(`/budgets/${budgetId}`, {
        method: 'PUT',
        body: JSON.stringify({
          limit_usd: payload.limitUsd,
          spent_usd: payload.spentUsd,
          period: payload.period,
          hard_limit: payload.hardLimit,
          status: payload.status,
        }),
      })
      return normalizeBudget(data)
    },
    check: async (payload: {
      estimatedCostUsd?: number
      agentId?: string
      projectId?: string
      workflowId?: string
      requestId?: string
    }): Promise<BudgetCheckResult> => {
      const data = await fetchApi<unknown>('/budgets/check', {
        method: 'POST',
        body: JSON.stringify({
          estimated_cost_usd: payload.estimatedCostUsd ?? 0,
          agent_id: payload.agentId,
          project_id: payload.projectId,
          workflow_id: payload.workflowId,
          request_id: payload.requestId,
        }),
      })
      const r = asRecord(data)
      return {
        allowed: bool(r.allowed, true),
        reason: typeof r.reason === 'string' ? r.reason : undefined,
        blockedScope: typeof (r.blocked_scope ?? r.blockedScope) === 'string'
          ? str(r.blocked_scope ?? r.blockedScope)
          : null,
        estimatedCostUsd: typeof (r.estimated_cost_usd ?? r.estimatedCostUsd) === 'number'
          ? num(r.estimated_cost_usd ?? r.estimatedCostUsd)
          : undefined,
        remainingByScope:
          r.remaining_by_scope && typeof r.remaining_by_scope === 'object'
            ? (r.remaining_by_scope as Record<string, number>)
            : undefined,
      }
    },
  },

  agents: {
    list: async (): Promise<AgentDefinition[]> => {
      const data = await fetchApi<unknown>('/agents')
      return asArray(data, normalizeAgent)
    },
    get: async (agentId: string): Promise<AgentDefinition> => {
      const data = await fetchApi<unknown>(`/agents/${agentId}`)
      return normalizeAgent(data)
    },
    execute: async (
      agentId: string,
      payload?: { task_id?: string; prompt?: string; input_payload?: Record<string, unknown> }
    ): Promise<AgentExecution> => {
      const data = await fetchApi<unknown>(`/agents/${agentId}/execute`, {
        method: 'POST',
        body: JSON.stringify(payload || {}),
      })
      const r = asRecord(data)
      return {
        id: str(r.id ?? r.execution_id),
        agentId: str(r.agent_id ?? r.agentId ?? agentId),
        taskDescription: str(r.task_description ?? r.taskDescription ?? payload?.prompt),
        status: (str(r.status, 'pending') as AgentExecution['status']),
        modelId: str(r.model_id ?? r.modelId, 'claude-sonnet-4'),
        createdAt: str(r.created_at ?? r.createdAt, new Date().toISOString()),
      }
    },
    getExecutions: async (agentId: string): Promise<AgentExecution[]> => {
      const data = await fetchApi<unknown>(`/agents/${agentId}/executions`)
      return asArray(data, (item) => {
        const r = asRecord(item)
        return {
          id: str(r.id),
          agentId: str(r.agent_id ?? r.agentId ?? agentId),
          taskDescription: str(r.task_description ?? r.taskDescription),
          status: (str(r.status, 'pending') as AgentExecution['status']),
          modelId: str(r.model_id ?? r.modelId),
          durationMs: typeof (r.duration_ms ?? r.durationMs) === 'number'
            ? num(r.duration_ms ?? r.durationMs)
            : undefined,
          error: typeof r.error === 'string' ? r.error : undefined,
          createdAt: str(r.created_at ?? r.createdAt, new Date().toISOString()),
          completedAt: typeof (r.completed_at ?? r.completedAt) === 'string'
            ? str(r.completed_at ?? r.completedAt)
            : undefined,
        }
      })
    },
  },

  projects: {
    list: async (): Promise<Project[]> => {
      const data = await fetchApi<unknown>('/projects')
      return asArray(data, normalizeProject)
    },
    create: async (payload: {
      name: string
      description?: string
      repositoryUrl?: string
    }): Promise<Project> => {
      const data = await fetchApi<unknown>('/projects', {
        method: 'POST',
        body: JSON.stringify({
          name: payload.name,
          description: payload.description,
          repository_url: payload.repositoryUrl,
        }),
      })
      return normalizeProject(data)
    },
    get: async (projectId: string): Promise<Project> => {
      const data = await fetchApi<unknown>(`/projects/${projectId}`)
      return normalizeProject(data)
    },
    delete: async (projectId: string): Promise<void> => {
      await fetchApi(`/projects/${projectId}`, {
        method: 'DELETE',
      })
    },
    listTasks: async (projectId: string): Promise<Task[]> => {
      const data = await fetchApi<unknown>(`/projects/${projectId}/tasks`)
      return asArray(data, normalizeTask)
    },
    createTask: async (
      projectId: string,
      payload: {
        title: string
        description?: string
        status?: TaskStatus
        priority?: TaskPriority
        assignedAgentId?: string
      }
    ): Promise<Task> => {
      const data = await fetchApi<unknown>(`/projects/${projectId}/tasks`, {
        method: 'POST',
        body: JSON.stringify({
          title: payload.title,
          description: payload.description,
          status: payload.status || 'todo',
          priority: payload.priority || 'medium',
          assigned_agent_id: payload.assignedAgentId,
        }),
      })
      return normalizeTask(data)
    },
    updateTask: async (
      taskId: string,
      payload: Partial<{
        title: string
        description: string
        status: TaskStatus
        priority: TaskPriority
        assignedAgentId: string
      }>
    ): Promise<Task> => {
      const data = await fetchApi<unknown>(`/projects/tasks/${taskId}`, {
        method: 'PUT',
        body: JSON.stringify({
          title: payload.title,
          description: payload.description,
          status: payload.status,
          priority: payload.priority,
          assigned_agent_id: payload.assignedAgentId,
        }),
      })
      return normalizeTask(data)
    },
  },

  memory: {
    list: async (
      filtersOrType?: MemoryListFilters | MemoryType
    ): Promise<Memory[]> => {
      const filters: MemoryListFilters =
        typeof filtersOrType === 'string'
          ? { type: filtersOrType }
          : filtersOrType ?? {}
      const params = new URLSearchParams()
      if (filters.type) params.set('type', filters.type)
      if (filters.projectId) params.set('project_id', filters.projectId)
      if (filters.scope) params.set('scope', filters.scope)
      for (const status of filters.statuses ?? []) params.append('status', status)
      for (const tag of filters.tags ?? []) params.append('tags', tag)
      if (filters.limit != null) params.set('limit', String(filters.limit))
      if (filters.offset != null) params.set('offset', String(filters.offset))
      const qs = params.toString()
      const data = await fetchApi<unknown>(`/memory${qs ? `?${qs}` : ''}`)
      return asArray(data, normalizeMemory)
    },
    search: async (
      query: string,
      typeOrOptions?: MemoryType | string | MemorySearchOptions
    ): Promise<Memory[]> => {
      const options: MemorySearchOptions =
        typeof typeOrOptions === 'string'
          ? { type: typeOrOptions }
          : typeOrOptions ?? {}
      const data = await fetchApi<unknown>('/memory/search', {
        method: 'POST',
        body: JSON.stringify({
          query,
          type: options.type ?? null,
          project_id: options.projectId ?? null,
          scope: options.scope ?? null,
          tags: options.tags ?? [],
          statuses: options.statuses && options.statuses.length > 0
            ? options.statuses
            : null,
          limit: options.limit ?? 50,
          offset: options.offset ?? 0,
          min_score: options.minScore ?? null,
          include_pending: options.includePending ?? false,
          record_access: options.recordAccess,
        }),
      })
      return asArray(data, normalizeMemory)
    },
    get: async (memoryId: string): Promise<Memory> => {
      const data = await fetchApi<unknown>(`/memory/${memoryId}`)
      return normalizeMemory(data)
    },
    create: async (
      content: string,
      type: MemoryType = 'semantic',
      tags: string[] = [],
      options?: {
        projectId?: string
        scope?: string
        importance?: number
        confidence?: number
        summary?: string
        sourceType?: string
        structuredData?: Record<string, unknown>
        metadata?: Record<string, unknown>
        expirationAt?: string | null
      }
    ): Promise<Memory> => {
      const data = await fetchApi<unknown>('/memory', {
        method: 'POST',
        body: JSON.stringify({
          content,
          type,
          tags,
          project_id: options?.projectId || null,
          scope: options?.scope || null,
          importance: options?.importance,
          confidence: options?.confidence,
          summary: options?.summary ?? '',
          source_type: options?.sourceType ?? 'user',
          structured_data: options?.structuredData ?? {},
          metadata: options?.metadata ?? {},
          expiration_at: options?.expirationAt ?? null,
        }),
      })
      return normalizeMemory(data)
    },
    update: async (
      memoryId: string,
      payload: MemoryUpdatePayload
    ): Promise<Memory> => {
      const body: Record<string, unknown> = {}
      if (payload.content !== undefined) body.content = payload.content
      if (payload.type !== undefined) body.type = payload.type
      if (payload.tags !== undefined) body.tags = payload.tags
      if (payload.projectId !== undefined) body.project_id = payload.projectId
      if (payload.scope !== undefined) body.scope = payload.scope
      if (payload.sourceType !== undefined) body.source_type = payload.sourceType
      if (payload.sourceId !== undefined) body.source_id = payload.sourceId
      if (payload.importance !== undefined) body.importance = payload.importance
      if (payload.confidence !== undefined) body.confidence = payload.confidence
      if (payload.summary !== undefined) body.summary = payload.summary
      if (payload.structuredData !== undefined) {
        body.structured_data = payload.structuredData
      }
      if (payload.metadata !== undefined) body.metadata = payload.metadata
      if (payload.status !== undefined) body.status = payload.status
      if (payload.approvalStatus !== undefined) {
        body.approval_status = payload.approvalStatus
      }
      if (payload.expirationAt !== undefined) {
        body.expiration_at = payload.expirationAt
      }
      const data = await fetchApi<unknown>(`/memory/${memoryId}`, {
        method: 'PATCH',
        body: JSON.stringify(body),
      })
      return normalizeMemory(data)
    },
    delete: async (memoryId: string): Promise<void> => {
      await fetchApi(`/memory/${memoryId}`, { method: 'DELETE' })
    },
    approve: async (memoryId: string): Promise<Memory> => {
      const data = await fetchApi<unknown>(`/memory/${memoryId}/approve`, {
        method: 'POST',
      })
      return normalizeMemory(data)
    },
    reject: async (memoryId: string): Promise<Memory> => {
      const data = await fetchApi<unknown>(`/memory/${memoryId}/reject`, {
        method: 'POST',
      })
      return normalizeMemory(data)
    },
    listPending: async (): Promise<Memory[]> => {
      const data = await fetchApi<unknown>('/memory/pending')
      return asArray(data, normalizeMemory)
    },
    getContradictions: async (): Promise<MemoryContradiction[]> => {
      const data = await fetchApi<unknown>('/memory/contradictions')
      return asArray(data, normalizeMemoryContradiction)
    },
    resolveContradiction: async (
      relationshipId: string,
      resolution: string,
      chosenMemoryId?: string
    ): Promise<{
      relationship?: MemoryRelationship
      chosenMemoryId?: string
      outdatedMemoryId?: string
    }> => {
      const data = await fetchApi<unknown>(
        `/memory/contradictions/${relationshipId}/resolve`,
        {
          method: 'POST',
          body: JSON.stringify({
            resolution,
            chosen_memory_id: chosenMemoryId ?? null,
          }),
        }
      )
      const r = asRecord(data)
      return {
        relationship: r.relationship
          ? normalizeMemoryRelationship(r.relationship)
          : undefined,
        chosenMemoryId:
          typeof (r.chosenMemoryId ?? r.chosen_memory_id) === 'string'
            ? str(r.chosenMemoryId ?? r.chosen_memory_id)
            : undefined,
        outdatedMemoryId:
          typeof (r.outdatedMemoryId ?? r.outdated_memory_id) === 'string'
            ? str(r.outdatedMemoryId ?? r.outdated_memory_id)
            : undefined,
      }
    },
    consolidate: async (
      apply = true
    ): Promise<MemoryConsolidationReport> => {
      const data = await fetchApi<unknown>('/memory/consolidate', {
        method: 'POST',
        body: JSON.stringify({ apply }),
      })
      return normalizeMemoryConsolidationReport(data)
    },
    getSources: async (memoryId: string): Promise<MemorySource[]> => {
      const data = await fetchApi<unknown>(`/memory/${memoryId}/sources`)
      return asArray(data, normalizeMemorySource)
    },
    getRelationships: async (
      memoryId: string
    ): Promise<MemoryRelationship[]> => {
      const data = await fetchApi<unknown>(`/memory/${memoryId}/relationships`)
      return asArray(data, normalizeMemoryRelationship)
    },
    getAccessLogs: async (memoryId: string): Promise<MemoryAccessLog[]> => {
      const data = await fetchApi<unknown>(`/memory/${memoryId}/access-logs`)
      return asArray(data, normalizeMemoryAccessLog)
    },
    getSettings: async (): Promise<MemorySettings> => {
      const data = await fetchApi<unknown>('/memory/settings')
      return normalizeMemorySettings(data)
    },
    updateSettings: async (
      payload: MemorySettingsUpdatePayload
    ): Promise<MemorySettings> => {
      const body: Record<string, unknown> = {}
      if (payload.autoCaptureEnabled !== undefined) {
        body.auto_capture_enabled = payload.autoCaptureEnabled
      }
      if (payload.approvalRequired !== undefined) {
        body.approval_required = payload.approvalRequired
      }
      if (payload.approvalImportanceThreshold !== undefined) {
        body.approval_importance_threshold = payload.approvalImportanceThreshold
      }
      if (payload.autoCaptureTypes !== undefined) {
        body.auto_capture_types = payload.autoCaptureTypes
      }
      if (payload.minConfidence !== undefined) {
        body.min_confidence = payload.minConfidence
      }
      if (payload.maxMemoriesPerExtraction !== undefined) {
        body.max_memories_per_extraction = payload.maxMemoriesPerExtraction
      }
      if (payload.retentionDays !== undefined) {
        body.retention_days = payload.retentionDays
      }
      if (payload.consolidationEnabled !== undefined) {
        body.consolidation_enabled = payload.consolidationEnabled
      }
      if (payload.duplicateThreshold !== undefined) {
        body.duplicate_threshold = payload.duplicateThreshold
      }
      if (payload.contradictionThreshold !== undefined) {
        body.contradiction_threshold = payload.contradictionThreshold
      }
      if (payload.contradictionImportanceThreshold !== undefined) {
        body.contradiction_importance_threshold =
          payload.contradictionImportanceThreshold
      }
      const data = await fetchApi<unknown>('/memory/settings', {
        method: 'PUT',
        body: JSON.stringify(body),
      })
      return normalizeMemorySettings(data)
    },
    exportData: async (
      includeAccessLogs = false
    ): Promise<Record<string, unknown>> => {
      const data = await fetchApi<unknown>(
        `/memory/export?include_access_logs=${includeAccessLogs ? 'true' : 'false'}`
      )
      return asRecord(data) as Record<string, unknown>
    },
    syncProject: async (
      projectId: string,
      knowledge?: Record<string, unknown>
    ): Promise<Record<string, unknown>> => {
      const data = await fetchApi<unknown>(
        `/memory/projects/${projectId}/sync`,
        {
          method: 'POST',
          body: JSON.stringify(knowledge ? { knowledge } : {}),
        }
      )
      return asRecord(data) as Record<string, unknown>
    },
  },

  dashboards: {
    getMetrics: async (): Promise<SystemMetrics> => {
      const data = await fetchApi<unknown>('/dashboards/metrics/summary')
      return normalizeMetrics(data)
    },
    getUsage: async (): Promise<UsageMetricItem[]> => {
      const data = await fetchApi<unknown>('/dashboards/metrics/usage')
      return asArray(data, (item) => {
        const r = asRecord(item)
        return {
          modelId: str(r.model_id ?? r.modelId, 'unknown'),
          runs: num(r.runs, 0),
          tokensUsed: num(r.tokens_used ?? r.tokensUsed, 0),
          costUsd: num(r.cost_usd ?? r.costUsd, 0),
        }
      })
    },
    getSummary: async (): Promise<DashboardSummary> => {
      const [metrics, usage] = await Promise.all([
        api.dashboards.getMetrics(),
        api.dashboards.getUsage().catch(() => []),
      ])
      return {
        metrics,
        usage,
      }
    },
  },

  settings: {
    get: async (): Promise<SystemSettings> => {
      const data = await fetchApi<unknown>('/settings')
      const r = asRecord(data)
      return {
        ...r,
        defaultModelId: str(r.default_model ?? r.defaultModelId ?? r.default_model_id, 'claude-sonnet-4'),
        defaultWorkspaceId: typeof (r.default_workspace ?? r.defaultWorkspaceId) === 'string'
          ? str(r.default_workspace ?? r.defaultWorkspaceId)
          : undefined,
        temperature: num(r.temperature, 0.7),
      }
    },
    update: async (payload: Partial<SystemSettings>): Promise<SystemSettings> => {
      const data = await fetchApi<unknown>('/settings', {
        method: 'PUT',
        body: JSON.stringify({
          default_model: payload.defaultModelId,
          default_workspace: payload.defaultWorkspaceId,
          temperature: payload.temperature,
        }),
      })
      const r = asRecord(data)
      return {
        ...r,
        defaultModelId: str(r.default_model ?? r.defaultModelId, payload.defaultModelId || 'claude-sonnet-4'),
        defaultWorkspaceId: typeof (r.default_workspace ?? r.defaultWorkspaceId) === 'string'
          ? str(r.default_workspace ?? r.defaultWorkspaceId)
          : undefined,
        temperature: num(r.temperature, payload.temperature ?? 0.7),
      }
    },
  },

  notes: {
    list: async (): Promise<Note[]> => {
      const data = await fetchApi<unknown>('/notes')
      return asArray(data, (item) => {
        const r = asRecord(item)
        return {
          id: str(r.id),
          workspaceId: typeof (r.workspaceId ?? r.workspace_id) === 'string' ? str(r.workspaceId ?? r.workspace_id) : undefined,
          projectId: typeof (r.projectId ?? r.project_id) === 'string' ? str(r.projectId ?? r.project_id) : undefined,
          title: str(r.title, 'Untitled Note'),
          content: str(r.content),
          contentType: 'markdown',
          tags: Array.isArray(r.tags) ? (r.tags as string[]) : [],
          isPinned: bool(r.isPinned ?? r.is_pinned, false),
          createdAt: str(r.createdAt ?? r.created_at, new Date().toISOString()),
          updatedAt: str(r.updatedAt ?? r.updated_at ?? r.createdAt ?? r.created_at, new Date().toISOString()),
        }
      })
    },
    create: async (payload: { title: string; content: string; tags?: string[] }): Promise<Note> => {
      const data = await fetchApi<unknown>('/notes', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
      const r = asRecord(data)
      return {
        id: str(r.id),
        title: str(r.title, payload.title),
        content: str(r.content, payload.content),
        contentType: 'markdown',
        tags: Array.isArray(r.tags) ? (r.tags as string[]) : payload.tags || [],
        isPinned: bool(r.isPinned ?? r.is_pinned, false),
        createdAt: str(r.createdAt ?? r.created_at, new Date().toISOString()),
        updatedAt: str(r.updatedAt ?? r.updated_at, new Date().toISOString()),
      }
    },
    update: async (
      noteId: string,
      payload: Partial<{ title: string; content: string; tags: string[] }>
    ): Promise<Note> => {
      const data = await fetchApi<unknown>(`/notes/${noteId}`, {
        method: 'PUT',
        body: JSON.stringify(payload),
      })
      const r = asRecord(data)
      return {
        id: str(r.id, noteId),
        title: str(r.title, payload.title || 'Untitled Note'),
        content: str(r.content, payload.content || ''),
        contentType: 'markdown',
        tags: Array.isArray(r.tags) ? (r.tags as string[]) : payload.tags || [],
        isPinned: bool(r.isPinned ?? r.is_pinned, false),
        createdAt: str(r.createdAt ?? r.created_at, new Date().toISOString()),
        updatedAt: str(r.updatedAt ?? r.updated_at, new Date().toISOString()),
      }
    },
  },

  knowledge: {
    getGraph: async (): Promise<{ nodes: KnowledgeNode[]; edges: KnowledgeEdge[] }> => {
      const data = await fetchApi<unknown>('/memory/graph')
      const r = asRecord(data)
      return {
        nodes: Array.isArray(r.nodes) ? (r.nodes as KnowledgeNode[]) : [],
        edges: Array.isArray(r.edges) ? (r.edges as KnowledgeEdge[]) : [],
      }
    },
  },

  automations: {
    list: async (): Promise<Automation[]> => {
      const data = await fetchApi<unknown>('/automations')
      return asArray(data, (item) => {
        const r = asRecord(item)
        return {
          id: str(r.id),
          name: str(r.name),
          description: typeof r.description === 'string' ? r.description : undefined,
          triggerType: (str(r.triggerType ?? r.trigger_type, 'manual') as Automation['triggerType']),
          triggerConfig: asRecord(r.triggerConfig ?? r.trigger_config),
          flowDefinition: asRecord(r.flowDefinition ?? r.flow_definition),
          isEnabled: bool(r.isEnabled ?? r.is_enabled, true),
          lastRunAt: typeof (r.lastRunAt ?? r.last_run_at) === 'string' ? str(r.lastRunAt ?? r.last_run_at) : undefined,
          runCount: num(r.runCount ?? r.run_count, 0),
        }
      })
    },
  },

  mcp: {
    listServers: async (): Promise<MCPServer[]> => {
      const data = await fetchApi<unknown>('/mcp/servers')
      return asArray(data, (item) => {
        const r = asRecord(item)
        return {
          id: str(r.id),
          name: str(r.name),
          description: typeof r.description === 'string' ? r.description : undefined,
          transport: (str(r.transport, 'stdio') as MCPServer['transport']),
          tools: Array.isArray(r.tools) ? (r.tools as MCPServer['tools']) : [],
          isEnabled: bool(r.isEnabled ?? r.is_enabled, true),
          healthStatus: (str(r.healthStatus ?? r.health_status ?? r.status, 'unknown') as MCPServer['healthStatus']),
          lastHealthCheck: typeof (r.lastHealthCheck ?? r.last_health_check) === 'string'
            ? str(r.lastHealthCheck ?? r.last_health_check)
            : undefined,
        }
      })
    },
  },

  search: {
    query: async (q: string, type?: string): Promise<Array<Record<string, unknown>>> => {
      const data = await fetchApi<unknown>('/search', {
        method: 'POST',
        body: JSON.stringify({ query: q, type: type ?? null }),
      })
      const r = asRecord(data)
      if (Array.isArray(data)) return data as Array<Record<string, unknown>>
      if (Array.isArray(r.results)) return r.results as Array<Record<string, unknown>>
      return []
    },
  },

  audit: {
    listRecent: async (limit = 20): Promise<ActivityLogEntry[]> => {
      const data = await fetchApi<unknown>(`/events?limit=${limit}`)
      return asArray(data, (item) => {
        const r = asRecord(item)
        return {
          id: str(r.id ?? r.event_id ?? crypto.randomUUID()),
          action: str(r.event_type ?? r.action ?? 'event'),
          resourceType: typeof (r.resource_type ?? r.task_id) === 'string'
            ? str(r.resource_type ?? r.task_id)
            : undefined,
          resourceId: typeof (r.resource_id ?? r.agent_id) === 'string'
            ? str(r.resource_id ?? r.agent_id)
            : undefined,
          actor: typeof r.actor === 'string' ? r.actor : undefined,
          details: asRecord(r.payload ?? r.details),
          timestamp: str(r.timestamp ?? r.created_at, new Date().toISOString()),
        }
      })
    },
  },

  terminal: {
    createSession: async (payload?: {
      projectId?: string
      cols?: number
      rows?: number
      timeoutSeconds?: number
    }): Promise<TerminalSession> => {
      const data = await fetchApi<unknown>('/terminal/sessions', {
        method: 'POST',
        body: JSON.stringify({
          project_id: payload?.projectId ?? 'default',
          cols: payload?.cols ?? 80,
          rows: payload?.rows ?? 24,
          timeout_seconds: payload?.timeoutSeconds,
        }),
      })
      return normalizeTerminalSession(data)
    },
    listSessions: async (): Promise<TerminalSession[]> => {
      const data = await fetchApi<unknown>('/terminal/sessions')
      const r = asRecord(data)
      if (Array.isArray(r.sessions)) return r.sessions.map(normalizeTerminalSession)
      return asArray(data, normalizeTerminalSession)
    },
    closeSession: async (sessionId: string): Promise<void> => {
      await fetchApi(`/terminal/sessions/${encodeURIComponent(sessionId)}`, {
        method: 'DELETE',
      })
    },
    getWsUrl: buildTerminalWsUrl,
  },

  tools: {
    list: async (): Promise<ToolDefinition[]> => {
      const data = await fetchApi<unknown>('/tools')
      const r = asRecord(data)
      if (Array.isArray(r.tools)) return r.tools.map(normalizeToolDefinition)
      return asArray(data, normalizeToolDefinition)
    },
    invoke: async (
      toolId: string,
      payload: ToolInvokeRequest
    ): Promise<ToolInvokeResult> => {
      const data = await fetchApi<unknown>(`/tools/${encodeURIComponent(toolId)}/invoke`, {
        method: 'POST',
        body: JSON.stringify({
          agent_id: payload.agentId,
          action: payload.action,
          arguments: payload.arguments,
          project_id: payload.projectId,
          task_id: payload.taskId,
          approval_id: payload.approvalId ?? undefined,
          timeout_seconds: payload.timeoutSeconds,
        }),
      })
      const r = asRecord(data)
      return {
        invocationId: str(r.invocation_id ?? r.invocationId),
        toolId: str(r.tool_id ?? r.toolId ?? toolId),
        action: str(r.action ?? payload.action),
        status: str(
          r.status,
          bool(r.success, true) ? 'completed' : 'failed'
        ),
        success: typeof r.success === 'boolean' ? r.success : undefined,
        exitCode:
          typeof (r.exit_code ?? r.exitCode) === 'number'
            ? num(r.exit_code ?? r.exitCode)
            : null,
        output: r.output,
        error: typeof r.error === 'string' ? r.error : null,
        durationMs:
          typeof (r.duration_ms ?? r.durationMs) === 'number'
            ? num(r.duration_ms ?? r.durationMs)
            : null,
        approvalId:
          typeof (r.approval_id ?? r.approvalId) === 'string'
            ? str(r.approval_id ?? r.approvalId)
            : null,
        resource: typeof r.resource === 'string' ? r.resource : null,
        reason: typeof r.reason === 'string' ? r.reason : null,
      }
    },
    listExecutions: async (filters?: {
      agentId?: string
      toolId?: string
      status?: string
      limit?: number
    }): Promise<ToolExecutionRecord[]> => {
      const query = new URLSearchParams()
      if (filters?.agentId) query.set('agent_id', filters.agentId)
      if (filters?.toolId) query.set('tool_id', filters.toolId)
      if (filters?.status) query.set('status', filters.status)
      if (typeof filters?.limit === 'number') query.set('limit', String(filters.limit))
      const qs = query.toString()
      const endpoint = qs ? `/tools/executions?${qs}` : '/tools/executions'
      const data = await fetchApi<unknown>(endpoint)
      const r = asRecord(data)
      if (Array.isArray(r.executions)) return r.executions.map(normalizeToolExecution)
      return asArray(data, normalizeToolExecution)
    },
  },

  // Orchestration (Phase 4)
  orchestration: {
    classify: async (text: string): Promise<IntentClassifyResult> => {
      const data = await fetchApi<unknown>('/orchestration/classify', {
        method: 'POST',
        body: JSON.stringify({ text }),
      })
      const r = asRecord(data)
      return {
        category: str(r.category, 'CHAT'),
        autonomyLevel: str(r.autonomy_level ?? r.autonomyLevel, 'conversational'),
        requiredPermission: str(r.required_permission ?? r.requiredPermission, 'read'),
        requiresApproval: bool(r.requires_approval ?? r.requiresApproval, false),
        confidence: num(r.confidence, 0),
        rationale: str(r.rationale),
        signals: Array.isArray(r.signals) ? (r.signals as string[]) : [],
      }
    },
    startRun: async (payload: {
      userRequest: string
      source?: string
      projectId?: string
      conversationId?: string
      maxIterations?: number
    }): Promise<OrchestrationRun> => {
      const data = await fetchApi<unknown>('/orchestration/runs', {
        method: 'POST',
        body: JSON.stringify({
          user_request: payload.userRequest,
          source: payload.source ?? 'chat',
          project_id: payload.projectId,
          conversation_id: payload.conversationId,
          max_iterations: payload.maxIterations ?? 3,
        }),
      })
      return normalizeOrchestrationRun(data)
    },
    listRuns: async (limit = 20): Promise<OrchestrationRun[]> => {
      const data = await fetchApi<unknown>(`/orchestration/runs?limit=${limit}`)
      return asArray(data, normalizeOrchestrationRun)
    },
    getRun: async (threadId: string): Promise<OrchestrationRun> => {
      const data = await fetchApi<unknown>(`/orchestration/runs/${encodeURIComponent(threadId)}`)
      return normalizeOrchestrationRun(data)
    },
    listCheckpoints: async (threadId: string, limit = 50): Promise<OrchestrationCheckpoint[]> => {
      const data = await fetchApi<unknown>(
        `/orchestration/runs/${encodeURIComponent(threadId)}/checkpoints?limit=${limit}`
      )
      return asArray(data, normalizeOrchestrationCheckpoint)
    },
    resumeRun: async (
      threadId: string,
      payload: {
        responseType: 'input' | 'approval' | 'escalation'
        answer?: string
        approved?: boolean
        decisionNote?: string
        selectedOption?: string
      }
    ): Promise<OrchestrationRun> => {
      const data = await fetchApi<unknown>(
        `/orchestration/runs/${encodeURIComponent(threadId)}/resume`,
        {
          method: 'POST',
          body: JSON.stringify({
            response_type: payload.responseType,
            answer: payload.answer,
            approved: payload.approved,
            decision_note: payload.decisionNote ?? '',
            selected_option: payload.selectedOption,
          }),
        }
      )
      return normalizeOrchestrationRun(data)
    },
  },

  // Durable Workflows & Visual Automation (Phase 6)
  workflows: {
    listExecutions: async (limit = 25): Promise<Record<string, unknown>[]> => {
      const data = await fetchApi<unknown>(`/workflows/executions?limit=${limit}`)
      return Array.isArray(data) ? (data as Record<string, unknown>[]) : []
    },
    startExecution: async (payload: {
      workflow_type: string
      category?: string
      stages?: string[]
      approval_stages?: string[]
    }): Promise<Record<string, unknown>> => {
      return fetchApi<Record<string, unknown>>('/workflows/executions', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
    },
    pauseExecution: async (executionId: string, reason = 'Manual pause'): Promise<Record<string, unknown>> => {
      return fetchApi<Record<string, unknown>>(
        `/workflows/executions/${encodeURIComponent(executionId)}/pause`,
        { method: 'POST', body: JSON.stringify({ reason }) }
      )
    },
    resumeExecution: async (
      executionId: string,
      payload: { approved?: boolean; human_input?: Record<string, unknown> } = {}
    ): Promise<Record<string, unknown>> => {
      return fetchApi<Record<string, unknown>>(
        `/workflows/executions/${encodeURIComponent(executionId)}/resume`,
        { method: 'POST', body: JSON.stringify(payload) }
      )
    },
    recoverInterrupted: async (): Promise<Record<string, unknown>[]> => {
      const data = await fetchApi<unknown>('/workflows/recover', { method: 'POST' })
      return Array.isArray(data) ? (data as Record<string, unknown>[]) : []
    },
    saveDefinition: async (def: Record<string, unknown>): Promise<Record<string, unknown>> => {
      return fetchApi<Record<string, unknown>>('/workflows/definitions', {
        method: 'POST',
        body: JSON.stringify(def),
      })
    },
    listDefinitions: async (): Promise<Record<string, unknown>[]> => {
      const data = await fetchApi<unknown>('/workflows/definitions')
      return Array.isArray(data) ? (data as Record<string, unknown>[]) : []
    },
    listSchedules: async (): Promise<Record<string, unknown>[]> => {
      const data = await fetchApi<unknown>('/workflows/schedules')
      return Array.isArray(data) ? (data as Record<string, unknown>[]) : []
    },
    createSchedule: async (payload: {
      workflow_id: string
      workflow_type?: string
      trigger_type: string
      config?: Record<string, unknown>
    }): Promise<Record<string, unknown>> => {
      return fetchApi<Record<string, unknown>>('/workflows/schedules', {
        method: 'POST',
        body: JSON.stringify(payload),
      })
    },
  },
}
