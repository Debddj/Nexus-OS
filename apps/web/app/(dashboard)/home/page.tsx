'use client'

import { Suspense, useCallback, useEffect, useState } from 'react'
import dynamic from 'next/dynamic'
import Link from 'next/link'
import { motion } from 'framer-motion'
import {
  Activity,
  ArrowUpRight,
  Brain,
  Clock,
  Cpu,
  Database,
  MessageSquare,
  Users,
  Zap,
} from 'lucide-react'
import { useAgentStore, useAppStore, useChatStore, useModelStore } from '@/stores'
import { api, isApiError } from '@/services/api'
import { EmptyState, ErrorBanner, LoadingState } from '@/components/ui/async-state'
import { formatCompact, formatRelativeTime } from '@/lib/utils'

const BrainScene = dynamic(
  () => import('@/components/brain/brain-scene').then((m) => m.BrainScene),
  { ssr: false, loading: () => <BrainPlaceholder /> }
)

function BrainPlaceholder() {
  return (
    <div className="w-full h-full flex items-center justify-center">
      <div className="flex flex-col items-center gap-3">
        <motion.div
          className="w-16 h-16 rounded-full"
          style={{
            background: 'radial-gradient(circle, rgba(99,102,241,0.2) 0%, transparent 70%)',
          }}
          animate={{ scale: [1, 1.1, 1], opacity: [0.5, 1, 0.5] }}
          transition={{ duration: 2, repeat: Infinity }}
        />
        <span className="text-xs" style={{ color: 'var(--text-ghost)', fontFamily: 'var(--font-mono)' }}>
          Loading neural network...
        </span>
      </div>
    </div>
  )
}

const containerVariants = {
  hidden: { opacity: 0 },
  visible: {
    opacity: 1,
    transition: { staggerChildren: 0.06, delayChildren: 0.1 },
  },
}

const itemVariants = {
  hidden: { opacity: 0, y: 12 },
  visible: { opacity: 1, y: 0, transition: { duration: 0.4, ease: [0.16, 1, 0.3, 1] as const } },
}

function getEventPresentation(eventType: string) {
  if (eventType.startsWith('agent.')) {
    return { icon: Users, color: 'var(--accent-emerald)' }
  }
  if (eventType.startsWith('model.')) {
    return { icon: Cpu, color: 'var(--accent-cyan)' }
  }
  if (eventType.startsWith('memory.')) {
    return { icon: Database, color: 'var(--accent-purple)' }
  }
  if (eventType.startsWith('chat.')) {
    return { icon: MessageSquare, color: 'var(--accent-indigo)' }
  }
  if (eventType.startsWith('brain.')) {
    return { icon: Brain, color: 'var(--accent-indigo-light)' }
  }
  return { icon: Activity, color: 'var(--accent-amber)' }
}

export default function HomePage() {
  const { brainState, metrics, recentEvents, setMetrics, setRecentEvents } = useAppStore()
  const { conversations, setConversations } = useChatStore()
  const { models, setModels } = useModelStore()
  const { agents, setAgents } = useAgentStore()

  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const loadOverview = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [modelsRes, agentsRes, convsRes, metricsRes, eventsRes] = await Promise.allSettled([
        api.models.list(),
        api.agents.list(),
        api.chat.listConversations(),
        api.dashboards.getMetrics(),
        api.audit.listRecent(15),
      ])

      if (modelsRes.status === 'fulfilled') setModels(modelsRes.value)
      if (agentsRes.status === 'fulfilled') setAgents(agentsRes.value)
      if (convsRes.status === 'fulfilled') setConversations(convsRes.value)
      if (metricsRes.status === 'fulfilled') setMetrics(metricsRes.value)
      if (eventsRes.status === 'fulfilled' && recentEvents.length === 0) {
        setRecentEvents(
          eventsRes.value.map((entry) => ({
            event_id: entry.id,
            event_type: entry.action,
            task_id: entry.resourceType ?? null,
            agent_id: entry.resourceId ?? null,
            timestamp: entry.timestamp,
            payload: entry.details ?? {},
          }))
        )
      }

      const firstError = [modelsRes, agentsRes, convsRes, metricsRes].find(
        (r): r is PromiseRejectedResult => r.status === 'rejected'
      )
      if (firstError) {
        setError(
          isApiError(firstError.reason)
            ? firstError.reason.detail
            : 'Some overview metrics could not be loaded.'
        )
      }
    } finally {
      setLoading(false)
    }
  }, [recentEvents.length, setAgents, setConversations, setMetrics, setModels, setRecentEvents])

  useEffect(() => {
    void loadOverview()
  }, [loadOverview])

  const activeModels = models.filter((m) =>
    m.status === 'online' || m.status === 'configured' || m.status === 'local_configured'
  ).length
  const activeAgents = agents.filter((a) => a.status !== 'idle').length

  const quickStats = [
    {
      label: 'Active Models',
      value: models.length > 0 ? `${activeModels}/${models.length}` : '0',
      icon: Cpu,
      color: 'var(--accent-cyan)',
      href: '/models',
    },
    {
      label: 'Agents Running',
      value: `${activeAgents}`,
      icon: Users,
      color: 'var(--accent-emerald)',
      href: '/agents',
    },
    {
      label: 'Conversations',
      value: `${conversations.length}`,
      icon: MessageSquare,
      color: 'var(--accent-indigo)',
      href: '/chat',
    },
    {
      label: 'Memories',
      value: formatCompact(metrics?.memoryCount ?? 0),
      icon: Database,
      color: 'var(--accent-purple)',
      href: '/memory',
    },
    {
      label: 'Tokens Today',
      value: formatCompact(metrics?.totalTokensToday ?? 0),
      icon: Zap,
      color: 'var(--accent-amber)',
      href: '/dashboards',
    },
    {
      label: 'Avg Latency',
      value: `${metrics?.avgLatencyMs ?? 0}ms`,
      icon: Clock,
      color: 'var(--accent-rose)',
      href: '/dashboards',
    },
  ]

  return (
    <motion.div
      className="h-full grid gap-3"
      style={{
        gridTemplateColumns: '1fr 1fr',
        gridTemplateRows: '340px 1fr',
      }}
      variants={containerVariants}
      initial="hidden"
      animate="visible"
    >
      {/* ── Brain Visualization (spans 2 columns) ─────────── */}
      <motion.div
        className="col-span-2 glass-panel relative overflow-hidden"
        variants={itemVariants}
      >
        <div className="absolute top-4 left-5 z-10">
          <h2 className="text-heading" style={{ color: 'var(--text-primary)' }}>
            Central Brain
          </h2>
          <p className="text-caption mt-1">Neural orchestration engine</p>
        </div>

        {/* Status badge */}
        <div className="absolute top-4 right-5 z-10">
          <div
            className="flex items-center gap-2 px-3 py-1.5 rounded-full text-xs font-medium"
            style={{
              background: brainState === 'idle'
                ? 'var(--accent-indigo-glow)'
                : 'var(--accent-cyan-glow)',
              color: brainState === 'idle'
                ? 'var(--accent-indigo-light)'
                : 'var(--accent-cyan)',
              border: `1px solid ${brainState === 'idle'
                ? 'rgba(99,102,241,0.2)'
                : 'rgba(34,211,238,0.2)'}`,
            }}
          >
            <motion.div
              className="w-1.5 h-1.5 rounded-full"
              style={{
                background: brainState === 'idle' ? 'var(--accent-indigo)' : 'var(--accent-cyan)',
              }}
              animate={brainState !== 'idle' ? { opacity: [1, 0.3, 1] } : {}}
              transition={{ duration: 1, repeat: Infinity }}
            />
            {brainState === 'idle' ? 'Standby' : brainState.charAt(0).toUpperCase() + brainState.slice(1)}
          </div>
        </div>

        {/* 3D Scene */}
        <Suspense fallback={<BrainPlaceholder />}>
          <BrainScene brainState={brainState} />
        </Suspense>
      </motion.div>

      {/* ── Quick Stats Grid ──────────────────────────────── */}
      <motion.div className="flex flex-col gap-3 min-h-0" variants={itemVariants}>
        <div className="flex items-center justify-between px-1">
          <h3 className="text-subheading" style={{ color: 'var(--text-primary)' }}>
            System Overview
          </h3>
        </div>

        {error && <ErrorBanner message={error} onRetry={() => void loadOverview()} />}

        <div className="grid grid-cols-2 gap-2 flex-1">
          {quickStats.map((stat) => {
            const Icon = stat.icon
            return (
              <Link key={stat.label} href={stat.href}>
                <motion.div
                  className="glass-panel p-3 h-full flex flex-col justify-between cursor-pointer group"
                  whileHover={{ scale: 1.02, borderColor: 'var(--border-strong)' }}
                  transition={{ type: 'spring', stiffness: 400, damping: 25 }}
                >
                  <div className="flex items-center justify-between">
                    <Icon size={16} style={{ color: stat.color }} />
                    <ArrowUpRight
                      size={12}
                      className="opacity-0 group-hover:opacity-100 transition-opacity"
                      style={{ color: 'var(--text-muted)' }}
                    />
                  </div>
                  <div className="mt-2">
                    <p className="text-lg font-semibold tabular-nums" style={{ color: 'var(--text-primary)' }}>
                      {loading ? '—' : stat.value}
                    </p>
                    <p className="text-[11px] mt-0.5" style={{ color: 'var(--text-muted)' }}>
                      {stat.label}
                    </p>
                  </div>
                </motion.div>
              </Link>
            )
          })}
        </div>
      </motion.div>

      {/* ── Recent Activity (Live SSE/WS + Audit Events) ───── */}
      <motion.div className="flex flex-col gap-3 min-h-0" variants={itemVariants}>
        <h3 className="text-subheading px-1" style={{ color: 'var(--text-primary)' }}>
          Recent Activity
        </h3>
        <div className="glass-panel p-4 flex-1 overflow-y-auto">
          {loading ? (
            <LoadingState label="Loading activity stream..." />
          ) : recentEvents.length === 0 ? (
            <EmptyState
              title="No recent activity"
              description="Live agent, chat, model, and task events will appear here in real time."
              icon={<Activity size={18} />}
            />
          ) : (
            <div className="flex flex-col gap-2.5">
              {recentEvents.slice(0, 20).map((evt) => {
                const { icon: Icon, color } = getEventPresentation(evt.event_type)
                const desc =
                  typeof evt.payload?.description === 'string'
                    ? evt.payload.description
                    : typeof evt.payload?.message === 'string'
                      ? evt.payload.message
                      : evt.agent_id
                        ? `${evt.event_type} · ${evt.agent_id}`
                        : evt.event_type

                return (
                  <motion.div
                    key={evt.event_id}
                    className="flex items-center gap-3 p-2 rounded-lg"
                    style={{ background: 'var(--bg-hover)' }}
                    initial={{ opacity: 0, x: -8 }}
                    animate={{ opacity: 1, x: 0 }}
                  >
                    <div
                      className="w-7 h-7 rounded-lg flex items-center justify-center flex-shrink-0"
                      style={{ background: `${color}18` }}
                    >
                      <Icon size={14} style={{ color }} />
                    </div>
                    <div className="flex-1 min-w-0">
                      <p className="text-xs truncate" style={{ color: 'var(--text-secondary)' }}>
                        {desc}
                      </p>
                      <p className="text-[10px] truncate" style={{ color: 'var(--text-ghost)', fontFamily: 'var(--font-mono)' }}>
                        {evt.event_type}
                      </p>
                    </div>
                    <span
                      className="text-[10px] flex-shrink-0"
                      style={{ color: 'var(--text-ghost)', fontFamily: 'var(--font-mono)' }}
                    >
                      {formatRelativeTime(evt.timestamp)}
                    </span>
                  </motion.div>
                )
              })}
            </div>
          )}
        </div>
      </motion.div>
    </motion.div>
  )
}
