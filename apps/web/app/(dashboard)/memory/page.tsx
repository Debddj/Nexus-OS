'use client'

import { useCallback, useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import {
  Brain,
  Clock,
  Code2,
  Database,
  Lightbulb,
  MessageSquare,
  Plus,
  Search,
  Tag,
  TrendingUp,
  X,
} from 'lucide-react'
import { api, isApiError } from '@/services/api'
import { EmptyState, ErrorBanner, LoadingState } from '@/components/ui/async-state'
import { formatRelativeTime } from '@/lib/utils'
import type { Memory, MemoryType } from '@/types'

const memoryTypeConfig: Record<
  MemoryType,
  { icon: typeof Database; color: string; label: string }
> = {
  semantic: { icon: Brain, color: 'var(--accent-indigo)', label: 'Semantic' },
  episodic: { icon: Clock, color: 'var(--accent-cyan)', label: 'Episodic' },
  procedural: { icon: Code2, color: 'var(--accent-emerald)', label: 'Procedural' },
  project: { icon: Database, color: 'var(--accent-amber)', label: 'Project' },
  personal: { icon: Lightbulb, color: 'var(--accent-purple)', label: 'Personal' },
  conversation: { icon: MessageSquare, color: 'var(--accent-rose)', label: 'Conversation' },
}

export default function MemoryPage() {
  const [memories, setMemories] = useState<Memory[]>([])
  const [query, setQuery] = useState('')
  const [selectedType, setSelectedType] = useState<MemoryType | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [showCreate, setShowCreate] = useState(false)
  const [newContent, setNewContent] = useState('')
  const [newType, setNewType] = useState<MemoryType>('semantic')
  const [creating, setCreating] = useState(false)

  const loadMemories = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const list = query.trim()
        ? await api.memory.search(query.trim(), selectedType ?? undefined)
        : await api.memory.list(selectedType ?? undefined)
      setMemories(list)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to load memories')
    } finally {
      setLoading(false)
    }
  }, [query, selectedType])

  useEffect(() => {
    void loadMemories()
  }, [loadMemories])

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newContent.trim() || creating) return
    setCreating(true)
    setError(null)
    try {
      const created = await api.memory.create(newContent.trim(), newType)
      setMemories((prev) => [created, ...prev])
      setNewContent('')
      setShowCreate(false)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to store memory')
    } finally {
      setCreating(false)
    }
  }

  return (
    <div className="h-full flex flex-col gap-3">
      {/* Header */}
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div>
          <h1 className="text-heading" style={{ color: 'var(--text-primary)' }}>
            Memory Explorer
          </h1>
          <p className="text-caption mt-0.5">{memories.length} memories stored</p>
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
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search memories..."
              className="bg-transparent border-none outline-none text-xs w-48"
              style={{ color: 'var(--text-primary)' }}
            />
          </div>
          <button
            onClick={() => setShowCreate((v) => !v)}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium"
            style={{
              background: 'var(--accent-indigo)',
              color: '#fff',
              border: 'none',
              cursor: 'pointer',
            }}
          >
            <Plus size={12} /> Add Memory
          </button>
        </div>
      </div>

      {error && <ErrorBanner message={error} onRetry={() => void loadMemories()} />}

      {showCreate && (
        <form onSubmit={handleCreate} className="glass-panel p-3 flex items-center gap-2">
          <select
            value={newType}
            onChange={(e) => setNewType(e.target.value as MemoryType)}
            className="px-2.5 py-1.5 rounded-lg text-xs"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-primary)',
            }}
          >
            {Object.entries(memoryTypeConfig).map(([type, cfg]) => (
              <option key={type} value={type}>
                {cfg.label}
              </option>
            ))}
          </select>
          <input
            type="text"
            value={newContent}
            onChange={(e) => setNewContent(e.target.value)}
            placeholder="Memory content..."
            className="flex-1 px-3 py-1.5 rounded-lg text-xs"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-primary)',
            }}
            required
          />
          <button
            type="submit"
            disabled={creating}
            className="px-3 py-1.5 rounded-lg text-xs font-medium"
            style={{ background: 'var(--accent-indigo)', color: '#fff', border: 'none', cursor: 'pointer' }}
          >
            {creating ? 'Saving...' : 'Save'}
          </button>
          <button
            type="button"
            onClick={() => setShowCreate(false)}
            className="p-1.5"
            style={{ background: 'transparent', border: 'none', color: 'var(--text-muted)', cursor: 'pointer' }}
          >
            <X size={14} />
          </button>
        </form>
      )}

      {/* Memory type filter cards */}
      <div className="grid grid-cols-6 gap-2">
        {(
          Object.entries(memoryTypeConfig) as [
            MemoryType,
            (typeof memoryTypeConfig)[MemoryType],
          ][]
        ).map(([type, config]) => {
          const Icon = config.icon
          const count = memories.filter((m) => m.type === type).length
          const isSelected = selectedType === type
          return (
            <motion.div
              key={type}
              onClick={() => setSelectedType(isSelected ? null : type)}
              className="glass-panel p-3 cursor-pointer"
              style={{
                borderColor: isSelected ? 'var(--border-active)' : 'var(--border-default)',
              }}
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
        {loading ? (
          <LoadingState label="Loading memories..." />
        ) : memories.length === 0 ? (
          <div className="flex-1 glass-panel">
            <EmptyState
              title="No memories found"
              description="Store a memory or run a search query to inspect stored knowledge."
              icon={<Database size={18} />}
            />
          </div>
        ) : (
          memories.map((memory, i) => {
            const config = memoryTypeConfig[memory.type] || memoryTypeConfig.semantic
            const Icon = config.icon

            return (
              <motion.div
                key={memory.id}
                className="glass-panel p-4"
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: i * 0.03 }}
              >
                <div className="flex items-start gap-3">
                  <div
                    className="w-8 h-8 rounded-lg flex items-center justify-center flex-shrink-0"
                    style={{
                      background: `${config.color}15`,
                      border: `1px solid ${config.color}20`,
                    }}
                  >
                    <Icon size={14} style={{ color: config.color }} />
                  </div>

                  <div className="flex-1 min-w-0">
                    <p className="text-xs" style={{ color: 'var(--text-primary)' }}>
                      {memory.content}
                    </p>

                    <div className="flex items-center gap-3 mt-2 flex-wrap">
                      <span
                        className="text-[10px] px-1.5 py-0.5 rounded"
                        style={{ background: `${config.color}15`, color: config.color }}
                      >
                        {config.label}
                      </span>

                      {memory.tags?.map((tag) => (
                        <span
                          key={tag}
                          className="text-[10px] flex items-center gap-0.5"
                          style={{ color: 'var(--text-ghost)' }}
                        >
                          <Tag size={9} /> {tag}
                        </span>
                      ))}

                      <span
                        className="text-[10px] flex items-center gap-0.5"
                        style={{ color: 'var(--text-ghost)' }}
                      >
                        <TrendingUp size={9} /> {(memory.importance * 100).toFixed(0)}%
                      </span>

                      <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                        {formatRelativeTime(memory.createdAt)}
                      </span>
                    </div>
                  </div>
                </div>
              </motion.div>
            )
          })
        )}
      </div>
    </div>
  )
}
