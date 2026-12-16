/**
 * Nexus OS — Real-time WebSocket Client Manager
 */

export type WebSocketMessageType = 
  | 'chat.token'
  | 'chat.done'
  | 'brain.state_change'
  | 'agent.status'
  | 'metrics.update'
  | 'notification'

export interface WebSocketMessage {
  type: WebSocketMessageType
  payload: any
}

type MessageHandler = (data: any) => void

export class NexusWebSocketClient {
  private ws: WebSocket | null = null
  private handlers: Map<WebSocketMessageType, Set<MessageHandler>> = new Map()
  private reconnectInterval = 3000
  private url: string

  constructor(url = 'ws://localhost:8000/api/v1/chat/ws') {
    this.url = url
  }

  connect() {
    try {
      this.ws = new WebSocket(this.url)

      this.ws.onopen = () => {
        console.log('⚡ Nexus OS WebSocket connected')
      }

      this.ws.onmessage = (event) => {
        try {
          const message: WebSocketMessage = JSON.parse(event.data)
          const typeHandlers = this.handlers.get(message.type)
          if (typeHandlers) {
            typeHandlers.forEach((handler) => handler(message.payload))
          }
        } catch (err) {
          console.error('Failed to parse WebSocket message:', err)
        }
      }

      this.ws.onclose = () => {
        console.warn('Nexus OS WebSocket disconnected. Reconnecting...')
        setTimeout(() => this.connect(), this.reconnectInterval)
      }

      this.ws.onerror = (err) => {
        console.error('Nexus OS WebSocket error:', err)
      }
    } catch (err) {
      console.error('WebSocket connection error:', err)
    }
  }

  subscribe(type: WebSocketMessageType, handler: MessageHandler) {
    if (!this.handlers.has(type)) {
      this.handlers.set(type, new Set())
    }
    this.handlers.get(type)!.add(handler)

    return () => {
      this.handlers.get(type)?.delete(handler)
    }
  }

  send(data: any) {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(data))
    } else {
      console.warn('WebSocket is not open. Message dropped:', data)
    }
  }

  disconnect() {
    if (this.ws) {
      this.ws.close()
      this.ws = null
    }
  }
}

export const wsClient = new NexusWebSocketClient()
