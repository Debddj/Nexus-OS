'use client'

import { useEffect, useState } from 'react'
import {
  wsClient,
  type WebSocketConnectionState,
  type WebSocketMessageType,
} from '@/services/websocket'
import { useAppStore } from '@/stores'
import { applyNexusEventToStores } from './use-events'
import type { StandardEvent } from '@/types'

/**
 * Subscribe to a Nexus OS WebSocket event channel for the component lifecycle.
 */
export function useWebSocketEvent(
  type: WebSocketMessageType,
  handler: (event: StandardEvent) => void,
) {
  useEffect(() => {
    return wsClient.subscribe(type, handler)
  }, [type, handler])
}

/**
 * Manage the lifecycle of the Nexus OS WebSocket client and sync connection state.
 */
export function useWebSocket(enabled = true) {
  const [status, setStatus] = useState<WebSocketConnectionState>(wsClient.getState())

  useEffect(() => {
    if (!enabled) {
      wsClient.disconnect()
      useAppStore.getState().setConnected(false)
      setStatus('disconnected')
      return
    }

    const unsubState = wsClient.onStateChange((next) => {
      setStatus(next)
      useAppStore.getState().setConnected(next === 'connected')
    })

    const unsubAll = wsClient.subscribeAll((event) => {
      applyNexusEventToStores(event)
    })

    wsClient.connect()

    return () => {
      unsubAll()
      unsubState()
      wsClient.disconnect()
    }
  }, [enabled])

  return {
    status,
    send: (data: Record<string, unknown>) => wsClient.send(data),
    sendEvent: wsClient.sendEvent.bind(wsClient),
  }
}
