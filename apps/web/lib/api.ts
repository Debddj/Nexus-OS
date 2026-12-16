/**
 * Nexus OS — Typed API Client for FastAPI Backend
 */

const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000/api/v1'

export async function fetchApi<T>(endpoint: string, options: RequestInit = {}): Promise<T> {
  const url = `${API_BASE_URL}${endpoint.startsWith('/') ? endpoint : `/${endpoint}`}`
  
  const headers = {
    'Content-Type': 'application/json',
    ...(options.headers || {}),
  }

  const response = await fetch(url, {
    ...options,
    headers,
  })

  if (!response.ok) {
    const errorText = await response.text()
    throw new Error(`API Error [${response.status}] ${response.statusText}: ${errorText}`)
  }

  return response.json()
}

// ── Specific Service API Clients ────────────────────────────────

export const api = {
  // Chat
  chat: {
    sendMessage: (message: string, modelId: string, conversationId?: string) =>
      fetchApi('/chat/completions', {
        method: 'POST',
        body: JSON.stringify({ message, model_id: modelId, conversation_id: conversationId }),
      }),
    getConversations: () => fetchApi('/chat/conversations'),
  },

  // Models
  models: {
    list: () => fetchApi('/models'),
    getStatus: (modelId: string) => fetchApi(`/models/${modelId}/status`),
  },

  // Agents
  agents: {
    list: () => fetchApi('/agents'),
    execute: (agentId: string) => fetchApi(`/agents/${agentId}/execute`, { method: 'POST' }),
  },

  // Memory
  memory: {
    search: (query: string, type?: string) =>
      fetchApi('/memory/search', {
        method: 'POST',
        body: JSON.stringify({ query, type }),
      }),
    create: (content: string, type = 'semantic') =>
      fetchApi('/memory', {
        method: 'POST',
        body: JSON.stringify({ content, type }),
      }),
  },

  // Dashboards
  dashboards: {
    getMetrics: () => fetchApi('/dashboards/metrics/summary'),
  },
}
