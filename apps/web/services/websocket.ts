/**
 * Nexus OS — Bidirectional Real-time WebSocket Client Manager
 * Typed to the standard Nexus event envelope:
 * { event_id, event_type, task_id, agent_id, timestamp, payload }
 */

import { API_BASE_URL } from './api'
import { normalizeStandardEvent } from './events'
import type { StandardEvent } from '@/types'

export type WebSocketMessageType =
  | 'chat.token'
  | 'chat.done'
  | 'chat.message'
  | 'chat.error'
  | 'brain.state_change'
  | 'agent.started'
  | 'agent.progress'
  | 'agent.completed'
  | 'agent.error'
  | 'agent.status'
  | 'task.created'
  | 'task.updated'
  | 'project.created'
  | 'model.status'
  | 'metrics.update'
  | 'notification'
  | string

export type WebSocketConnectionState = 'disconnected' | 'connecting' | 'connected' | 'reconnecting'
export type WebSocketMessage = StandardEvent
type MessageHandler = (event: StandardEvent) => void
type StateListener = (state: WebSocketConnectionState) => void

function deriveWsUrl(path = '/events/ws'): string {
  if (path === '/chat/ws' && process.env.NEXT_PUBLIC_CHAT_WS_URL) {
    return process.env.NEXT_PUBLIC_CHAT_WS_URL
  }
  if (path === '/events/ws' && process.env.NEXT_PUBLIC_WS_URL) {
    return process.env.NEXT_PUBLIC_WS_URL
  }
  const wsBase = API_BASE_URL.replace(/^http/, 'ws')
  return `${wsBase}${path}`
}

export class NexusWebSocketClient {
  private ws: WebSocket | null = null
  private handlers: Map<string, Set<MessageHandler>> = new Map()
  private wildcardHandlers: Set<MessageHandler> = new Set()
  private stateListeners: Set<StateListener> = new Set()
  private connectionState: WebSocketConnectionState = 'disconnected'
  private shouldReconnect = false
  private reconnectAttempts = 0
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null
  private readonly maxReconnectDelayMs = 30_000
  private url: string

  constructor(url = deriveWsUrl('/events/ws')) {
    this.url = url
  }

  public setUrl(url: string) {
    this.url = url
  }

  public getState(): WebSocketConnectionState {
    return this.connectionState
  }

  private setState(next: WebSocketConnectionState) {
    this.connectionState = next
    this.stateListeners.forEach((listener) => listener(next))
  }

  public onStateChange(listener: StateListener): () => void {
    this.stateListeners.add(listener)
    listener(this.connectionState)
    return () => {
      this.stateListeners.delete(listener)
    }
  }

  public connect() {
    if (typeof window === 'undefined' || typeof WebSocket === 'undefined') {
      return
    }
    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      return
    }

    this.shouldReconnect = true
    this.clearReconnectTimer()
    this.setState(this.reconnectAttempts > 0 ? 'reconnecting' : 'connecting')

    try {
      const ws = new WebSocket(this.url)
      this.ws = ws

      ws.onopen = () => {
        this.reconnectAttempts = 0
        this.setState('connected')
      }

      ws.onmessage = (event) => {
        try {
          const parsed = JSON.parse(event.data)
          const normalized = normalizeStandardEvent(parsed)
          if (normalized) {
            this.dispatch(normalized)
          }
        } catch (err) {
          console.error('Failed to parse WebSocket message:', err)
        }
      }

      ws.onclose = () => {
        this.ws = null
        if (this.shouldReconnect) {
          this.setState('reconnecting')
          this.scheduleReconnect()
        } else {
          this.setState('disconnected')
        }
      }

      ws.onerror = () => {
        // onclose handles cleanup & backoff reconnect
      }
    } catch {
      if (this.shouldReconnect) {
        this.setState('reconnecting')
        this.scheduleReconnect()
      } else {
        this.setState('disconnected')
      }
    }
  }

  private dispatch(event: StandardEvent) {
    this.wildcardHandlers.forEach((handler) => handler(event))

    const exact = this.handlers.get(event.event_type)
    if (exact) {
      exact.forEach((handler) => handler(event))
    }

    const prefix = event.event_type.split('.')[0]
    const prefixHandlers = this.handlers.get(`${prefix}.*`)
    if (prefixHandlers) {
      prefixHandlers.forEach((handler) => handler(event))
    }
  }

  private scheduleReconnect() {
    this.clearReconnectTimer()
    const delay = Math.min(1000 * 2 ** this.reconnectAttempts, this.maxReconnectDelayMs)
    this.reconnectAttempts += 1
    this.reconnectTimer = setTimeout(() => {
      if (this.shouldReconnect) {
        this.connect()
      }
    }, delay)
  }

  private clearReconnectTimer() {
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer)
      this.reconnectTimer = null
    }
  }

  public subscribe(type: WebSocketMessageType, handler: MessageHandler): () => void {
    if (type === '*') {
      return this.subscribeAll(handler)
    }
    if (!this.handlers.has(type)) {
      this.handlers.set(type, new Set())
    }
    this.handlers.get(type)!.add(handler)
    return () => {
      this.handlers.get(type)?.delete(handler)
    }
  }

  public subscribeAll(handler: MessageHandler): () => void {
    this.wildcardHandlers.add(handler)
    return () => {
      this.wildcardHandlers.delete(handler)
    }
  }

  public send(data: Record<string, unknown>): boolean {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(data))
      return true
    }
    return false
  }

  public sendEvent(
    eventType: string,
    payload: Record<string, unknown>,
    meta?: { taskId?: string; agentId?: string }
  ): boolean {
    const envelope: StandardEvent = {
      event_id: crypto.randomUUID(),
      event_type: eventType,
      task_id: meta?.taskId ?? null,
      agent_id: meta?.agentId ?? null,
      timestamp: new Date().toISOString(),
      payload,
    }
    return this.send(envelope as unknown as Record<string, unknown>)
  }

  public disconnect() {
    this.shouldReconnect = false
    this.clearReconnectTimer()
    if (this.ws) {
      this.ws.close()
      this.ws = null
    }
    this.setState('disconnected')
  }
}

export const wsClient = new NexusWebSocketClient(deriveWsUrl('/events/ws'))
export const chatWsClient = new NexusWebSocketClient(deriveWsUrl('/chat/ws'))
