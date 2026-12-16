// ═══════════════════════════════════════════════════════════════
// NEXUS OS — Global App Store (Zustand)
// ═══════════════════════════════════════════════════════════════

import { create } from 'zustand'
import type {
  BrainState,
  Conversation,
  Message,
  ModelConfig,
  AgentDefinition,
  NexusNotification,
  SystemMetrics,
  Workspace,
} from '@/types'

// ── App Store ─────────────────────────────────────────────────
interface AppState {
  // Sidebar & navigation
  isSidebarCollapsed: boolean
  activePage: string
  isCommandPaletteOpen: boolean

  // Brain state
  brainState: BrainState

  // Current workspace
  activeWorkspaceId: string | null
  workspaces: Workspace[]

  // Notifications
  notifications: NexusNotification[]
  unreadCount: number

  // System metrics
  metrics: SystemMetrics | null

  // WebSocket connected
  isConnected: boolean

  // Actions
  setSidebarCollapsed: (collapsed: boolean) => void
  setActivePage: (page: string) => void
  setCommandPaletteOpen: (open: boolean) => void
  setBrainState: (state: BrainState) => void
  setActiveWorkspace: (id: string) => void
  setWorkspaces: (workspaces: Workspace[]) => void
  addNotification: (notification: NexusNotification) => void
  markNotificationRead: (id: string) => void
  clearNotifications: () => void
  setMetrics: (metrics: SystemMetrics) => void
  setConnected: (connected: boolean) => void
}

export const useAppStore = create<AppState>((set) => ({
  isSidebarCollapsed: false,
  activePage: 'home',
  isCommandPaletteOpen: false,
  brainState: 'idle',
  activeWorkspaceId: null,
  workspaces: [],
  notifications: [],
  unreadCount: 0,
  metrics: null,
  isConnected: false,

  setSidebarCollapsed: (collapsed) => set({ isSidebarCollapsed: collapsed }),
  setActivePage: (page) => set({ activePage: page }),
  setCommandPaletteOpen: (open) => set({ isCommandPaletteOpen: open }),
  setBrainState: (state) => set({ brainState: state }),
  setActiveWorkspace: (id) => set({ activeWorkspaceId: id }),
  setWorkspaces: (workspaces) => set({ workspaces }),
  addNotification: (notification) =>
    set((state) => ({
      notifications: [notification, ...state.notifications].slice(0, 100),
      unreadCount: state.unreadCount + 1,
    })),
  markNotificationRead: (id) =>
    set((state) => ({
      notifications: state.notifications.map((n) =>
        n.id === id ? { ...n, isRead: true } : n
      ),
      unreadCount: Math.max(0, state.unreadCount - 1),
    })),
  clearNotifications: () => set({ notifications: [], unreadCount: 0 }),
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
  setActiveConversation: (id) => set({ activeConversationId: id }),
  addMessage: (conversationId, message) =>
    set((state) => ({
      messages: {
        ...state.messages,
        [conversationId]: [...(state.messages[conversationId] || []), message],
      },
    })),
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
  setModels: (models: ModelConfig[]) => void
  updateModelStatus: (id: string, status: ModelConfig['status']) => void
}

export const useModelStore = create<ModelState>((set) => ({
  models: [],
  setModels: (models) => set({ models }),
  updateModelStatus: (id, status) =>
    set((state) => ({
      models: state.models.map((m) => (m.id === id ? { ...m, status } : m)),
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
        a.id === id ? { ...a, status, currentTask } : a
      ),
    })),
}))
