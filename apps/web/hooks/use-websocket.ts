'use client'

import { useEffect } from 'react'
import { wsClient, type WebSocketMessageType } from '@/services/websocket'

/**
 * Subscribe to a Nexus OS WebSocket event channel for the component lifecycle.
 */
export function useWebSocketEvent(
  type: WebSocketMessageType,
  handler: (payload: unknown) => void,
) {
  useEffect(() => {
    return wsClient.subscribe(type, handler)
  }, [type, handler])
}
