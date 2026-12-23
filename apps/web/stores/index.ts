// ═══════════════════════════════════════════════════════════════
// NEXUS OS — Global App & Domain Stores (Zustand)
// ═══════════════════════════════════════════════════════════════

import { create } from 'zustand'
import { api, isApiError } from '@/services/api'
import { eventsClient } from '@/services/events'
import { wsClient } from '@/services/websocket'
import type {
  AgentDefinition,
  AuthUser,
  BenchmarkResult,
  BrainState,
  BudgetRecord,
  Conversation,
  Message,
  ModelConfig,
  NexusNotification,
  OrchestrationRun,
  Project,
  RoutingDecision,
  StandardEvent,
  SystemMetrics,
  Task,
  Workspace,
} from '@/types'

// ── Auth Store ────────────────────────────────────────────────
interface AuthState {
  user: AuthUser | null
  isAuthenticated: boolean
  isCheckingSession: boolean
  hasCheckedSession: boolean
  authError: string | null

  checkSession: () => Promise<boolean>
  login: (email: string, password: string) => Promise<AuthUser>
  logout: () => Promise<void>
  clearSession: () => void
  clearError: () => void
}

export const useAuthStore = create<AuthState>((set) => ({
  user: null,
  isAuthenticated: false,
  isCheckingSession: false,
  hasCheckedSession: false,
  authError: null,

  checkSession: async () => {
    set({ isCheckingSession: true, authError: null })
    try {
      const user = await api.auth.me()
      set({
        user,
        isAuthenticated: true,
        isCheckingSession: false,
        hasCheckedSession: true,
      })
      return true
    } catch {
      set({
        user: null,
        isAuthenticated: false,
        isCheckingSession: false,
        hasCheckedSession: true,
      })
      return false
    }
  },

  login: async (email: string, password: string) => {
    set({ isCheckingSession: true, authError: null })
    try {
      const user = await api.auth.login({ email, password })
      set({
        user,
        isAuthenticated: true,
        isCheckingSession: false,
        hasCheckedSession: true,
        authError: null,
      })
      return user
    } catch (err) {
      const message = isApiError(err)
        ? err.detail
        : err instanceof Error
          ? err.message
          : 'Authentication failed'
      set({
        user: null,
        isAuthenticated: false,
        isCheckingSession: false,
        hasCheckedSession: true,
        authError: message,
      })
      throw err
    }
  },

  logout: async () => {
    try {
      await api.auth.logout()
    } catch {
      // Clear client session state even if server session already expired
    } finally {
      eventsClient.disconnect()
      wsClient.disconnect()
      set({
        user: null,
        isAuthenticated: false,
        isCheckingSession: false,
        hasCheckedSession: true,
        authError: null,
      })
    }
  },

  clearSession: () => {
    eventsClient.disconnect()
    wsClient.disconnect()
    set({
      user: null,
      isAuthenticated: false,
      isCheckingSession: false,
      hasCheckedSession: true,
    })
  },

  clearError: () => set({ authError: null }),
}))

// ── App Store ─────────────────────────────────────────────────
interface AppState {
  // Sidebar & navigation
  isSidebarCollapsed: boolean
  activePage: string
  isCommandPaletteOpen: boolean
  isNotificationDrawerOpen: boolean

  // Brain state
  brainState: BrainState

  // Current workspace
  activeWorkspaceId: string | null
  workspaces: Workspace[]

  // Notifications & live events
  notifications: NexusNotification[]
  unreadCount: number
  recentEvents: StandardEvent[]

  // System metrics
  metrics: SystemMetrics | null

  // Realtime connection status
  isConnected: boolean

  // Actions
  setSidebarCollapsed: (collapsed: boolean) => void
  setActivePage: (page: string) => void
  setCommandPaletteOpen: (open: boolean) => void
  setNotificationDrawerOpen: (open: boolean) => void
  setBrainState: (state: BrainState) => void
  setActiveWorkspace: (id: string) => void
  setWorkspaces: (workspaces: Workspace[]) => void
  addNotification: (notification: NexusNotification) => void
  markNotificationRead: (id: string) => void
  clearNotifications: () => void
  pushEvent: (event: StandardEvent) => void
  setRecentEvents: (events: StandardEvent[]) => void
  setMetrics: (metrics: SystemMetrics) => void
  setConnected: (connected: boolean) => void
}

export const useAppStore = create<AppState>((set) => ({
  isSidebarCollapsed: false,
  activePage: 'home',
  isCommandPaletteOpen: false,
  isNotificationDrawerOpen: false,
  brainState: 'idle',
  activeWorkspaceId: null,
  workspaces: [],
  notifications: [],
  unreadCount: 0,
  recentEvents: [],
  metrics: null,
  isConnected: false,

  setSidebarCollapsed: (collapsed) => set({ isSidebarCollapsed: collapsed }),
  setActivePage: (page) => set({ activePage: page }),
  setCommandPaletteOpen: (open) => set({ isCommandPaletteOpen: open }),
  setNotificationDrawerOpen: (open) => set({ isNotificationDrawerOpen: open }),
  setBrainState: (state) => set({ brainState: state }),
  setActiveWorkspace: (id) => set({ activeWorkspaceId: id }),
  setWorkspaces: (workspaces) => set({ workspaces }),
  addNotification: (notification) =>
    set((state) => ({
      notifications: [notification, ...state.notifications].slice(0, 100),
      unreadCount: state.unreadCount + (notification.isRead ? 0 : 1),
    })),
  markNotificationRead: (id) =>
    set((state) => {
      const target = state.notifications.find((n) => n.id === id)
      const shouldDecrement = target && !target.isRead
      return {
        notifications: state.notifications.map((n) =>
          n.id === id ? { ...n, isRead: true } : n
        ),
        unreadCount: shouldDecrement ? Math.max(0, state.unreadCount - 1) : state.unreadCount,
      }
    }),
  clearNotifications: () => set({ notifications: [], unreadCount: 0 }),
  pushEvent: (event) =>
    set((state) => {
      if (state.recentEvents.some((e) => e.event_id === event.event_id)) {
        return state
      }
      return {
        recentEvents: [event, ...state.recentEvents].slice(0, 50),
      }
    }),
  setRecentEvents: (events) => set({ recentEvents: events.slice(0, 50) }),
  setMetrics: (metrics) => set({ metrics }),
  setConnected: (connected) => set({ isConnected: connected }),
}))

// ── Chat Store ────────────────────────────────────────────────
interface ChatState {
  conversations: Conversation[]
  activeConversationId: string | null
  messages: Record<string, Message[]>
  isStreaming: boolean
  streamingContent: string
  selectedModelId: string

  setConversations: (conversations: Conversation[]) => void
  upsertConversation: (conversation: Conversation) => void
  removeConversation: (id: string) => void
  setActiveConversation: (id: string | null) => void
  addMessage: (conversationId: string, message: Message) => void
  setMessages: (conversationId: string, messages: Message[]) => void
  setStreaming: (streaming: boolean) => void
  appendStreamToken: (token: string) => void
  clearStream: () => void
  setSelectedModel: (modelId: string) => void
}

export const useChatStore = create<ChatState>((set) => ({
  conversations: [],
  activeConversationId: null,
  messages: {},
  isStreaming: false,
  streamingContent: '',
  selectedModelId: 'claude-sonnet-4',

  setConversations: (conversations) => set({ conversations }),
  upsertConversation: (conversation) =>
    set((state) => {
      const exists = state.conversations.some((c) => c.id === conversation.id)
      if (!exists) {
        return { conversations: [conversation, ...state.conversations] }
      }
      return {
        conversations: state.conversations.map((c) =>
          c.id === conversation.id ? { ...c, ...conversation } : c
        ),
      }
    }),
  removeConversation: (id) =>
    set((state) => {
      const nextMessages = { ...state.messages }
      delete nextMessages[id]
      return {
        conversations: state.conversations.filter((c) => c.id !== id),
        messages: nextMessages,
        activeConversationId: state.activeConversationId === id ? null : state.activeConversationId,
      }
    }),
  setActiveConversation: (id) => set({ activeConversationId: id }),
  addMessage: (conversationId, message) =>
    set((state) => {
      const existing = state.messages[conversationId] || []
      if (existing.some((m) => m.id === message.id)) {
        return state
      }
      return {
        messages: {
          ...state.messages,
          [conversationId]: [...existing, message],
        },
      }
    }),
  setMessages: (conversationId, messages) =>
    set((state) => ({
      messages: { ...state.messages, [conversationId]: messages },
    })),
  setStreaming: (streaming) => set({ isStreaming: streaming }),
  appendStreamToken: (token) =>
    set((state) => ({ streamingContent: state.streamingContent + token })),
  clearStream: () => set({ streamingContent: '' }),
  setSelectedModel: (modelId) => set({ selectedModelId: modelId }),
}))

// ── Model Store ───────────────────────────────────────────────
interface ModelState {
  models: ModelConfig[]
  benchmarks: BenchmarkResult[]
  lastRoutingDecision: RoutingDecision | null
  setModels: (models: ModelConfig[]) => void
  setBenchmarks: (benchmarks: BenchmarkResult[]) => void
  upsertBenchmark: (benchmark: BenchmarkResult) => void
  setLastRoutingDecision: (decision: RoutingDecision | null) => void
  updateModelStatus: (
    id: string,
    status: ModelConfig['status'],
    latencyMs?: number,
    errorCount?: number,
    lastError?: string | null
  ) => void
}

export const useModelStore = create<ModelState>((set) => ({
  models: [],
  benchmarks: [],
  lastRoutingDecision: null,
  setModels: (models) => set({ models }),
  setBenchmarks: (benchmarks) => set({ benchmarks }),
  upsertBenchmark: (benchmark) =>
    set((state) => {
      const idx = state.benchmarks.findIndex(
        (b) => b.modelId === benchmark.modelId && b.category === benchmark.category
      )
      if (idx >= 0) {
        const next = [...state.benchmarks]
        next[idx] = benchmark
        return { benchmarks: next }
      }
      return { benchmarks: [benchmark, ...state.benchmarks] }
    }),
  setLastRoutingDecision: (decision) => set({ lastRoutingDecision: decision }),
  updateModelStatus: (id, status, latencyMs, errorCount, lastError) =>
    set((state) => ({
      models: state.models.map((m) =>
        m.id === id || m.modelId === id
          ? {
              ...m,
              status,
              healthStatus: status,
              ...(latencyMs !== undefined ? { latencyMs } : {}),
              ...(errorCount !== undefined ? { errorCount } : {}),
              ...(lastError !== undefined ? { lastError } : {}),
            }
          : m
      ),
    })),
}))

// ── Budget Store ──────────────────────────────────────────────
interface BudgetState {
  budgets: BudgetRecord[]
  setBudgets: (budgets: BudgetRecord[]) => void
  upsertBudget: (budget: BudgetRecord) => void
  updateBudgetSpent: (id: string, spentUsd: number) => void
}

export const useBudgetStore = create<BudgetState>((set) => ({
  budgets: [],
  setBudgets: (budgets) => set({ budgets }),
  upsertBudget: (budget) =>
    set((state) => {
      const exists = state.budgets.some((b) => b.id === budget.id)
      return {
        budgets: exists
          ? state.budgets.map((b) => (b.id === budget.id ? budget : b))
          : [budget, ...state.budgets],
      }
    }),
  updateBudgetSpent: (id, spentUsd) =>
    set((state) => ({
      budgets: state.budgets.map((b) => (b.id === id ? { ...b, spentUsd } : b)),
    })),
}))

// ── Agent Store ───────────────────────────────────────────────
interface AgentState {
  agents: AgentDefinition[]
  setAgents: (agents: AgentDefinition[]) => void
  updateAgentStatus: (id: string, status: AgentDefinition['status'], task?: string) => void
}

export const useAgentStore = create<AgentState>((set) => ({
  agents: [],
  setAgents: (agents) => set({ agents }),
  updateAgentStatus: (id, status, currentTask) =>
    set((state) => ({
      agents: state.agents.map((a) =>
        a.id === id || a.slug === id ? { ...a, status, currentTask } : a
      ),
    })),
}))

// ── Orchestration Store (Phase 4) ────────────────────────────
interface OrchestrationState {
  runs: OrchestrationRun[]
  activeThreadId: string | null
  liveStatus: Record<
    string,
    {
      activeNode?: string
      currentAgent?: string | null
      delegationReason?: string
      workflowType?: string
      status?: string
      lastError?: string | null
    }
  >
  setRuns: (runs: OrchestrationRun[]) => void
  upsertRun: (run: OrchestrationRun) => void
  setActiveThreadId: (threadId: string | null) => void
  patchLive: (
    threadId: string,
    patch: {
      activeNode?: string
      currentAgent?: string | null
      delegationReason?: string
      workflowType?: string
      status?: string
      lastError?: string | null
    }
  ) => void
}

export const useOrchestrationStore = create<OrchestrationState>((set) => ({
  runs: [],
  activeThreadId: null,
  liveStatus: {},
  setRuns: (runs) => set({ runs }),
  upsertRun: (run) =>
    set((state) => {
      const exists = state.runs.some((r) => r.threadId === run.threadId)
      return {
        runs: exists
          ? state.runs.map((r) => (r.threadId === run.threadId ? run : r))
          : [run, ...state.runs],
      }
    }),
  setActiveThreadId: (activeThreadId) => set({ activeThreadId }),
  patchLive: (threadId, patch) =>
    set((state) => ({
      liveStatus: {
        ...state.liveStatus,
        [threadId]: { ...(state.liveStatus[threadId] || {}), ...patch },
      },
    })),
}))

// ── Project Store ─────────────────────────────────────────────
interface ProjectState {
  projects: Project[]
  activeProjectId: string | null
  tasksByProject: Record<string, Task[]>
  setProjects: (projects: Project[]) => void
  setActiveProjectId: (id: string | null) => void
  setTasksForProject: (projectId: string, tasks: Task[]) => void
  upsertTask: (projectId: string, task: Task) => void
  removeTask: (projectId: string, taskId: string) => void
}

export const useProjectStore = create<ProjectState>((set) => ({
  projects: [],
  activeProjectId: null,
  tasksByProject: {},
  setProjects: (projects) => set({ projects }),
  setActiveProjectId: (id) => set({ activeProjectId: id }),
  setTasksForProject: (projectId, tasks) =>
    set((state) => ({
      tasksByProject: { ...state.tasksByProject, [projectId]: tasks },
    })),
  upsertTask: (projectId, task) =>
    set((state) => {
      const current = state.tasksByProject[projectId] || []
      const exists = current.some((t) => t.id === task.id)
      return {
        tasksByProject: {
          ...state.tasksByProject,
          [projectId]: exists
            ? current.map((t) => (t.id === task.id ? task : t))
            : [...current, task],
        },
      }
    }),
  removeTask: (projectId, taskId) =>
    set((state) => ({
      tasksByProject: {
        ...state.tasksByProject,
        [projectId]: (state.tasksByProject[projectId] || []).filter((t) => t.id !== taskId),
      },
    })),
}))
