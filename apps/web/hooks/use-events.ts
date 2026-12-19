'use client'

import { useEffect, useState } from 'react'
import {
  eventsClient,
  type EventSourceStatus,
  type StandardEventHandler,
} from '@/services/events'
import {
  useAgentStore,
  useAppStore,
  useBudgetStore,
  useChatStore,
  useModelStore,
  useOrchestrationStore,
  useProjectStore,
} from '@/stores'
import {
  normalizeBenchmark,
  normalizeMessage,
  normalizeMetrics,
  normalizeTask,
} from '@/services/api'
import type { BrainState, ModelStatus, StandardEvent } from '@/types'

/**
 * Subscribe to a specific Nexus OS SSE event type.
 */
export function useNexusEvent(eventType: string, handler: StandardEventHandler) {
  useEffect(() => {
    return eventsClient.subscribe(eventType, handler)
  }, [eventType, handler])
}

/**
 * Subscribe to all Nexus OS SSE events.
 */
export function useAllNexusEvents(handler: StandardEventHandler) {
  useEffect(() => {
    return eventsClient.subscribeAll(handler)
  }, [handler])
}

/**
 * Route an incoming standard Nexus event into global Zustand stores.
 */
export function applyNexusEventToStores(event: StandardEvent) {
  const appStore = useAppStore.getState()
  const agentStore = useAgentStore.getState()
  const modelStore = useModelStore.getState()
  const budgetStore = useBudgetStore.getState()
  const chatStore = useChatStore.getState()
  const projectStore = useProjectStore.getState()

  appStore.pushEvent(event)

  const payload = event.payload || {}

  switch (event.event_type) {
    case 'brain.state_change':
    case 'brain.thinking': {
      const nextState = (payload.state ?? payload.brain_state ?? 'thinking') as BrainState
      appStore.setBrainState(nextState)
      break
    }
    case 'brain.decided': {
      appStore.setBrainState('executing')
      break
    }
    case 'agent.started': {
      const id = event.agent_id || (typeof payload.agent_id === 'string' ? payload.agent_id : '')
      if (id) {
        const desc = typeof payload.description === 'string'
          ? payload.description
          : typeof payload.task === 'string'
            ? payload.task
            : undefined
        agentStore.updateAgentStatus(id, 'executing', desc)
      }
      appStore.setBrainState('executing')
      break
    }
    case 'agent.progress': {
      const id = event.agent_id || (typeof payload.agent_id === 'string' ? payload.agent_id : '')
      if (id) {
        const msg = typeof payload.message === 'string' ? payload.message : undefined
        agentStore.updateAgentStatus(id, 'thinking', msg)
      }
      break
    }
    case 'agent.completed': {
      const id = event.agent_id || (typeof payload.agent_id === 'string' ? payload.agent_id : '')
      if (id) {
        agentStore.updateAgentStatus(id, 'idle', undefined)
      }
      appStore.setBrainState('idle')
      break
    }
    case 'agent.error': {
      const id = event.agent_id || (typeof payload.agent_id === 'string' ? payload.agent_id : '')
      if (id) {
        agentStore.updateAgentStatus(id, 'error', typeof payload.error === 'string' ? payload.error : undefined)
      }
      appStore.setBrainState('error')
      break
    }
    case 'agent.status': {
      const id = event.agent_id || (typeof payload.agent_id === 'string' ? payload.agent_id : '')
      const status = typeof payload.status === 'string' ? payload.status : 'idle'
      if (id) {
        agentStore.updateAgentStatus(
          id,
          status as 'idle' | 'thinking' | 'executing' | 'waiting' | 'error',
          typeof payload.current_task === 'string' ? payload.current_task : undefined
        )
      }
      break
    }
    case 'model.status':
    case 'model.tested':
    case 'model.health_updated': {
      const modelId = typeof payload.model_id === 'string'
        ? payload.model_id
        : typeof payload.modelId === 'string'
          ? payload.modelId
          : ''
      const nextStatus = (payload.health_status ?? payload.status) as ModelStatus | undefined
      if (modelId && typeof nextStatus === 'string') {
        modelStore.updateModelStatus(
          modelId,
          nextStatus,
          typeof (payload.latency_ms ?? payload.avg_latency_ms) === 'number'
            ? Number(payload.latency_ms ?? payload.avg_latency_ms)
            : undefined,
          typeof payload.error_count === 'number' ? payload.error_count : undefined,
          typeof payload.last_error === 'string' ? payload.last_error : undefined
        )
      }
      break
    }
    case 'model.routed': {
      const selectedModel = typeof (payload.selected_model ?? payload.selectedModel) === 'string'
        ? String(payload.selected_model ?? payload.selectedModel)
        : ''
      if (selectedModel) {
        modelStore.setLastRoutingDecision({
          selectedModel,
          fallbackChain: Array.isArray(payload.fallback_chain)
            ? (payload.fallback_chain as string[])
            : [],
          taskType: typeof payload.task_type === 'string' ? payload.task_type : 'general',
          reason: typeof payload.reason === 'string' ? payload.reason : '',
          estimatedCostUsd: typeof payload.estimated_cost_usd === 'number'
            ? payload.estimated_cost_usd
            : 0,
        })
      }
      break
    }
    case 'model.fallback_triggered': {
      const selected = typeof payload.selected_model === 'string' ? payload.selected_model : 'fallback'
      const attempted = Array.isArray(payload.attempted_models)
        ? (payload.attempted_models as string[]).join(' → ')
        : ''
      appStore.addNotification({
        id: event.event_id,
        title: 'Model Fallback Triggered',
        body: attempted
          ? `Fell back to ${selected} after ${attempted}`
          : `Fell back to ${selected}`,
        level: 'warning',
        source: 'model-router',
        isRead: false,
        createdAt: event.timestamp,
      })
      break
    }
    case 'budget.threshold_reached': {
      const budgetId = typeof payload.budget_id === 'string' ? payload.budget_id : ''
      if (budgetId && typeof payload.spent_usd === 'number') {
        budgetStore.updateBudgetSpent(budgetId, payload.spent_usd)
      }
      appStore.addNotification({
        id: event.event_id,
        title: 'Budget Threshold Reached',
        body: typeof payload.message === 'string'
          ? payload.message
          : `Scope ${String(payload.scope_type || 'global')} reached ${String(payload.utilization_percent ?? '')}% utilization`,
        level: 'warning',
        source: 'budget-manager',
        isRead: false,
        createdAt: event.timestamp,
      })
      break
    }
    case 'benchmark.completed': {
      if (payload.model_id && payload.category) {
        modelStore.upsertBenchmark(normalizeBenchmark(payload))
      }
      const overallPct = typeof payload.overall_score === 'number'
        ? ` (${Math.round(payload.overall_score * 100)}%)`
        : ''
      appStore.addNotification({
        id: event.event_id,
        title: 'Benchmark Completed',
        body: `Completed benchmark for ${String(payload.model_id || 'model')}${overallPct}`,
        level: 'success',
        source: 'evaluations',
        isRead: false,
        createdAt: event.timestamp,
      })
      break
    }
    case 'metrics.update': {
      appStore.setMetrics(normalizeMetrics(payload))
      break
    }
    case 'notification': {
      appStore.addNotification({
        id: event.event_id,
        title: typeof payload.title === 'string' ? payload.title : 'System Event',
        body: typeof payload.body === 'string'
          ? payload.body
          : typeof payload.description === 'string'
            ? payload.description
            : event.event_type,
        level: (['info', 'success', 'warning', 'error'].includes(String(payload.level))
          ? payload.level
          : 'info') as 'info' | 'success' | 'warning' | 'error',
        source: event.agent_id || (typeof payload.source === 'string' ? payload.source : undefined),
        isRead: false,
        createdAt: event.timestamp,
      })
      break
    }
    case 'chat.token': {
      const token = typeof payload.token === 'string' ? payload.token : ''
      if (token) {
        chatStore.setStreaming(true)
        chatStore.appendStreamToken(token)
      }
      break
    }
    case 'chat.message':
    case 'chat.message.created': {
      const convId = typeof payload.conversation_id === 'string'
        ? payload.conversation_id
        : typeof payload.conversationId === 'string'
          ? payload.conversationId
          : chatStore.activeConversationId
      if (convId && payload.content) {
        chatStore.addMessage(convId, normalizeMessage({ ...payload, conversation_id: convId }))
      }
      break
    }
    case 'chat.done': {
      chatStore.setStreaming(false)
      chatStore.clearStream()
      break
    }
    case 'task.created':
    case 'task.updated': {
      const taskObj = payload.task && typeof payload.task === 'object' ? payload.task : payload
      const task = normalizeTask(taskObj)
      if (task.id && task.projectId) {
        projectStore.upsertTask(task.projectId, task)
      }
      break
    }
    case 'orchestration.started':
    case 'orchestration.node_entered':
    case 'orchestration.delegated':
    case 'orchestration.interrupt':
    case 'orchestration.resumed':
    case 'orchestration.recovery':
    case 'orchestration.error':
    case 'orchestration.completed': {
      const threadId = typeof payload.thread_id === 'string' ? payload.thread_id : ''
      if (threadId) {
        useOrchestrationStore.getState().patchLive(threadId, {
          activeNode: typeof payload.active_node === 'string' ? payload.active_node : undefined,
          currentAgent: event.agent_id ?? (typeof payload.agent_id === 'string' ? payload.agent_id : undefined),
          delegationReason: typeof payload.reason === 'string' ? payload.reason : undefined,
          workflowType: typeof payload.workflow_type === 'string' ? payload.workflow_type : undefined,
          status: typeof payload.status === 'string' ? payload.status : undefined,
          lastError: typeof payload.error === 'string' ? payload.error : undefined,
        })
      }
      if (event.event_type === 'orchestration.interrupt') {
        const interruptObj =
          payload.interrupt && typeof payload.interrupt === 'object'
            ? (payload.interrupt as Record<string, unknown>)
            : {}
        appStore.addNotification({
          id: event.event_id,
          title: 'Human Input Required',
          body: typeof interruptObj.question === 'string'
            ? interruptObj.question
            : `Thread ${threadId} paused for review.`,
          level: 'warning',
          source: 'central-intelligence',
          isRead: false,
          createdAt: event.timestamp,
        })
      } else if (event.event_type === 'orchestration.error') {
        appStore.addNotification({
          id: event.event_id,
          title: 'Orchestration Error',
          body: typeof payload.error === 'string' ? payload.error : 'Workflow error',
          level: 'error',
          source: 'central-intelligence',
          isRead: false,
          createdAt: event.timestamp,
        })
      }
      break
    }
    default:
      break
  }
}

/**
 * Manage the lifecycle of the Nexus OS SSE EventSource stream.
 */
export function useEventStream(enabled = true): EventSourceStatus {
  const [status, setStatus] = useState<EventSourceStatus>(eventsClient.getStatus())

  useEffect(() => {
    if (!enabled) {
      eventsClient.disconnect()
      setStatus('disconnected')
      return
    }

    const unsubStatus = eventsClient.onStatusChange((next) => {
      setStatus(next)
      if (next === 'connected') {
        useAppStore.getState().setConnected(true)
      }
    })
    const unsubEvents = eventsClient.subscribeAll((event) => {
      applyNexusEventToStores(event)
    })

    eventsClient.connect()

    return () => {
      unsubEvents()
      unsubStatus()
      eventsClient.disconnect()
    }
  }, [enabled])

  return status
}
