'use client'

import { Suspense } from 'react'
import dynamic from 'next/dynamic'
import { motion } from 'framer-motion'
import { useAppStore, useChatStore, useModelStore, useAgentStore } from '@/stores'
import { formatCompact, formatCost } from '@/lib/utils'
import {
  Brain, MessageSquare, Cpu, Users, Database, Zap,
  ArrowUpRight, Activity, Clock,
} from 'lucide-react'
import Link from 'next/link'

// Lazy load the 3D brain visualization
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

export default function HomePage() {
  const { brainState, metrics } = useAppStore()
  const { conversations } = useChatStore()
  const { models } = useModelStore()
  const { agents } = useAgentStore()

  const activeModels = models.filter((m) => m.status === 'online').length
  const activeAgents = agents.filter((a) => a.status !== 'idle').length

  const quickStats = [
    {
      label: 'Active Models',
      value: `${activeModels}/${models.length || 12}`,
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
      value: `${conversations.length || 0}`,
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
      <motion.div className="flex flex-col gap-3" variants={itemVariants}>
        <h3 className="text-subheading px-1" style={{ color: 'var(--text-primary)' }}>
          System Overview
        </h3>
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
                      {stat.value}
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

      {/* ── Recent Activity ───────────────────────────────── */}
      <motion.div className="flex flex-col gap-3" variants={itemVariants}>
        <h3 className="text-subheading px-1" style={{ color: 'var(--text-primary)' }}>
          Recent Activity
        </h3>
        <div className="glass-panel p-4 flex-1 overflow-y-auto">
          {/* Placeholder activity items */}
          <div className="flex flex-col gap-3">
            {[
              { icon: Brain, text: 'System initialized', time: 'Just now', color: 'var(--accent-indigo)' },
              { icon: Cpu, text: 'Models health check passed', time: '2m ago', color: 'var(--accent-cyan)' },
              { icon: Database, text: 'Memory store connected', time: '2m ago', color: 'var(--accent-purple)' },
              { icon: Activity, text: 'All subsystems online', time: '3m ago', color: 'var(--accent-emerald)' },
            ].map((item, i) => {
              const Icon = item.icon
              return (
                <motion.div
                  key={i}
                  className="flex items-center gap-3 p-2 rounded-lg"
                  style={{ background: 'var(--bg-hover)' }}
                  initial={{ opacity: 0, x: -10 }}
                  animate={{ opacity: 1, x: 0 }}
                  transition={{ delay: 0.5 + i * 0.1 }}
                >
                  <div
                    className="w-7 h-7 rounded-lg flex items-center justify-center flex-shrink-0"
                    style={{ background: `${item.color}15` }}
                  >
                    <Icon size={14} style={{ color: item.color }} />
                  </div>
                  <div className="flex-1 min-w-0">
                    <p className="text-xs" style={{ color: 'var(--text-secondary)' }}>{item.text}</p>
                  </div>
                  <span className="text-[10px] flex-shrink-0" style={{
                    color: 'var(--text-ghost)',
                    fontFamily: 'var(--font-mono)',
                  }}>
                    {item.time}
                  </span>
                </motion.div>
              )
            })}
          </div>
        </div>
      </motion.div>
    </motion.div>
  )
}
