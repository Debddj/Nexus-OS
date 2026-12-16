'use client'

import { motion } from 'framer-motion'
import {
  Database, Search, Clock, Tag, TrendingUp, Brain,
  MessageSquare, Code2, Lightbulb, Filter,
} from 'lucide-react'
import { formatRelativeTime } from '@/lib/utils'
import type { Memory, MemoryType } from '@/types'

const sampleMemories: Partial<Memory>[] = [
  { id: '1', type: 'semantic', content: 'Next.js 15 uses App Router with React Server Components for optimal performance', importance: 0.9, tags: ['nextjs', 'frontend'], accessCount: 12, createdAt: new Date(Date.now() - 3600000).toISOString() },
  { id: '2', type: 'episodic', content: 'User prefers Claude Sonnet 4 for coding tasks and GPT-4o for creative writing', importance: 0.85, tags: ['preference', 'models'], accessCount: 8, createdAt: new Date(Date.now() - 7200000).toISOString() },
  { id: '3', type: 'procedural', content: 'When debugging TypeScript errors, first check tsconfig.json paths then node_modules', importance: 0.7, tags: ['debugging', 'typescript'], accessCount: 5, createdAt: new Date(Date.now() - 86400000).toISOString() },
  { id: '4', type: 'project', content: 'Nexus OS uses a monorepo architecture with Turborepo, Next.js frontend and FastAPI backend', importance: 0.95, tags: ['nexus-os', 'architecture'], accessCount: 20, createdAt: new Date(Date.now() - 1800000).toISOString() },
  { id: '5', type: 'semantic', content: 'LangGraph StateGraph supports cycles and conditional branching for complex agent workflows', importance: 0.8, tags: ['langgraph', 'agents'], accessCount: 6, createdAt: new Date(Date.now() - 43200000).toISOString() },
  { id: '6', type: 'personal', content: 'User timezone is IST (UTC+5:30), prefers dark mode, single-user local deployment', importance: 0.75, tags: ['preferences'], accessCount: 3, createdAt: new Date(Date.now() - 172800000).toISOString() },
]

const memoryTypeConfig: Record<MemoryType, { icon: typeof Database; color: string; label: string }> = {
  semantic: { icon: Brain, color: 'var(--accent-indigo)', label: 'Semantic' },
  episodic: { icon: Clock, color: 'var(--accent-cyan)', label: 'Episodic' },
  procedural: { icon: Code2, color: 'var(--accent-emerald)', label: 'Procedural' },
  project: { icon: Database, color: 'var(--accent-amber)', label: 'Project' },
  personal: { icon: Lightbulb, color: 'var(--accent-purple)', label: 'Personal' },
  conversation: { icon: MessageSquare, color: 'var(--accent-rose)', label: 'Conversation' },
}

export default function MemoryPage() {
  return (
    <div className="h-full flex flex-col gap-3">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-heading" style={{ color: 'var(--text-primary)' }}>Memory Explorer</h1>
          <p className="text-caption mt-0.5">{sampleMemories.length} memories stored</p>
        </div>
        <div className="flex items-center gap-2">
          <div
            className="flex items-center gap-2 px-3 py-1.5 rounded-lg"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
            }}
          >
            <Search size={14} style={{ color: 'var(--text-muted)' }} />
            <input
              type="text"
              placeholder="Search memories..."
              className="bg-transparent border-none outline-none text-xs w-48"
              style={{ color: 'var(--text-primary)' }}
            />
          </div>
          <button className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs"
                  style={{ background: 'var(--bg-hover)', border: '1px solid var(--border-default)', color: 'var(--text-secondary)', cursor: 'pointer' }}>
            <Filter size={12} /> Filter
          </button>
        </div>
      </div>

      {/* Memory type summary */}
      <div className="grid grid-cols-6 gap-2">
        {(Object.entries(memoryTypeConfig) as [MemoryType, typeof memoryTypeConfig[MemoryType]][]).map(([type, config]) => {
          const Icon = config.icon
          const count = sampleMemories.filter((m) => m.type === type).length
          return (
            <motion.div
              key={type}
              className="glass-panel p-3 cursor-pointer"
              whileHover={{ scale: 1.02 }}
            >
              <div className="flex items-center gap-2 mb-1">
                <Icon size={14} style={{ color: config.color }} />
                <span className="text-[10px] font-medium" style={{ color: config.color }}>
                  {config.label}
                </span>
              </div>
              <p className="text-lg font-semibold tabular-nums" style={{ color: 'var(--text-primary)' }}>
                {count}
              </p>
            </motion.div>
          )
        })}
      </div>

      {/* Memory list */}
      <div className="flex-1 overflow-y-auto flex flex-col gap-2">
        {sampleMemories.map((memory, i) => {
          const config = memoryTypeConfig[memory.type as MemoryType]
          const Icon = config?.icon || Database

          return (
            <motion.div
              key={memory.id}
              className="glass-panel p-4 cursor-pointer"
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: i * 0.05 }}
              whileHover={{ borderColor: 'var(--border-strong)' }}
            >
              <div className="flex items-start gap-3">
                <div
                  className="w-8 h-8 rounded-lg flex items-center justify-center flex-shrink-0"
                  style={{ background: `${config?.color}15`, border: `1px solid ${config?.color}20` }}
                >
                  <Icon size={14} style={{ color: config?.color }} />
                </div>

                <div className="flex-1 min-w-0">
                  <p className="text-xs" style={{ color: 'var(--text-primary)' }}>{memory.content}</p>

                  <div className="flex items-center gap-3 mt-2">
                    <span className="text-[10px] px-1.5 py-0.5 rounded"
                          style={{ background: `${config?.color}15`, color: config?.color }}>
                      {config?.label}
                    </span>

                    {memory.tags?.map((tag) => (
                      <span key={tag} className="text-[10px] flex items-center gap-0.5"
                            style={{ color: 'var(--text-ghost)' }}>
                        <Tag size={9} /> {tag}
                      </span>
                    ))}

                    <span className="text-[10px] flex items-center gap-0.5"
                          style={{ color: 'var(--text-ghost)' }}>
                      <TrendingUp size={9} /> {((memory.importance ?? 0) * 100).toFixed(0)}%
                    </span>

                    <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                      {formatRelativeTime(memory.createdAt!)}
                    </span>
                  </div>
                </div>
              </div>
            </motion.div>
          )
        })}
      </div>
    </div>
  )
}
