/**
 * Nexus OS — Real-time Server-Sent Events (SSE) Client
 * Subscribes to one-way standard event stream with credentials.
 */

import { API_BASE_URL } from './api'
import type { StandardEvent } from '@/types'

export type EventSourceStatus = 'disconnected' | 'connecting' | 'connected' | 'error'
export type StandardEventHandler = (event: StandardEvent) => void
export type EventSourceStatusListener = (status: EventSourceStatus) => void

export function normalizeStandardEvent(raw: unknown): StandardEvent | null {
  if (!raw || typeof raw !== 'object') return null
  const r = raw as Record<string, unknown>
  const eventType = typeof r.event_type === 'string'
    ? r.event_type
    : typeof r.type === 'string'
      ? r.type
      : null

  if (!eventType) return null

  return {
    event_id: typeof r.event_id === 'string' ? r.event_id : crypto.randomUUID(),
    event_type: eventType,
    task_id: typeof r.task_id === 'string' ? r.task_id : null,
    agent_id: typeof r.agent_id === 'string' ? r.agent_id : null,
    timestamp: typeof r.timestamp === 'string' ? r.timestamp : new Date().toISOString(),
    payload:
      r.payload && typeof r.payload === 'object'
        ? (r.payload as Record<string, unknown>)
        : {},
  }
}

export class NexusEventSourceClient {
  private source: EventSource | null = null
  private handlers: Map<string, Set<StandardEventHandler>> = new Map()
  private wildcardHandlers: Set<StandardEventHandler> = new Set()
  private statusListeners: Set<EventSourceStatusListener> = new Set()
  private status: EventSourceStatus = 'disconnected'
  private shouldReconnect = false
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null
  private reconnectAttempts = 0
  private readonly maxReconnectDelayMs = 30_000
  private url: string

  constructor(url = `${API_BASE_URL}/events/stream`) {
    this.url = url
  }

  public setUrl(url: string) {
    this.url = url
  }

  public getStatus(): EventSourceStatus {
    return this.status
  }

  private updateStatus(next: EventSourceStatus) {
    this.status = next
    this.statusListeners.forEach((listener) => listener(next))
  }

  public onStatusChange(listener: EventSourceStatusListener): () => void {
    this.statusListeners.add(listener)
    listener(this.status)
    return () => {
      this.statusListeners.delete(listener)
    }
  }

  public connect() {
    if (typeof window === 'undefined' || typeof EventSource === 'undefined') {
      return
    }
    if (this.source && (this.source.readyState === EventSource.OPEN || this.source.readyState === EventSource.CONNECTING)) {
      return
    }

    this.shouldReconnect = true
    this.clearReconnectTimer()
    this.updateStatus('connecting')

    try {
      const source = new EventSource(this.url, { withCredentials: true })
      this.source = source

      source.onopen = () => {
        this.reconnectAttempts = 0
        this.updateStatus('connected')
      }

      source.onmessage = (msg) => {
        try {
          const parsed = JSON.parse(msg.data)
          const event = normalizeStandardEvent(parsed)
          if (event) {
            this.dispatch(event)
          }
        } catch {
          // Ignore non-JSON heartbeat/comment frames
        }
      }

      source.onerror = () => {
        this.updateStatus('error')
        if (this.source) {
          this.source.close()
          this.source = null
        }
        if (this.shouldReconnect) {
          this.scheduleReconnect()
        }
      }
    } catch {
      this.updateStatus('error')
      if (this.shouldReconnect) {
        this.scheduleReconnect()
      }
    }
  }

  private dispatch(event: StandardEvent) {
    this.wildcardHandlers.forEach((handler) => handler(event))

    const exact = this.handlers.get(event.event_type)
    if (exact) {
      exact.forEach((handler) => handler(event))
    }

    // Prefix matching (e.g., "agent.*" matches "agent.started")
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

  public subscribe(eventType: string, handler: StandardEventHandler): () => void {
    if (eventType === '*') {
      return this.subscribeAll(handler)
    }
    if (!this.handlers.has(eventType)) {
      this.handlers.set(eventType, new Set())
    }
    this.handlers.get(eventType)!.add(handler)
    return () => {
      this.handlers.get(eventType)?.delete(handler)
    }
  }

  public subscribeAll(handler: StandardEventHandler): () => void {
    this.wildcardHandlers.add(handler)
    return () => {
      this.wildcardHandlers.delete(handler)
    }
  }

  public disconnect() {
    this.shouldReconnect = false
    this.clearReconnectTimer()
    if (this.source) {
      this.source.close()
      this.source = null
    }
    this.updateStatus('disconnected')
  }
}

export const eventsClient = new NexusEventSourceClient()
