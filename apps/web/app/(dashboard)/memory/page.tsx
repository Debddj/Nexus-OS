'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { motion } from 'framer-motion'
import {
  AlertTriangle,
  Brain,
  CheckCircle2,
  Clock,
  Code2,
  Database,
  Download,
  Eye,
  GitMerge,
  Lightbulb,
  MessageSquare,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  Settings2,
  Tag,
  Trash2,
  TrendingUp,
  X,
  XCircle,
} from 'lucide-react'
import { api, isApiError } from '@/services/api'
import { EmptyState, ErrorBanner, LoadingState } from '@/components/ui/async-state'
import { formatRelativeTime } from '@/lib/utils'
import { MemorySettingsPanel } from '@/components/memory/memory-settings-panel'
import { MemoryFormModal } from '@/components/memory/memory-form-modal'
import { MemoryDetailDrawer } from '@/components/memory/memory-detail-drawer'
import {
  memoryStatusMeta,
  memoryTypeMeta,
} from '@/components/memory/memory-constants'
import type {
  Memory,
  MemoryContradiction,
  MemoryType,
  Project,
} from '@/types'

type Tab = 'browse' | 'pending' | 'contradictions'

const ALL_STATUSES = ['active', 'pending_approval', 'outdated', 'rejected']

const TYPE_ICONS: Record<MemoryType, typeof Database> = {
  semantic: Brain,
  episodic: Clock,
  procedural: Code2,
  project: Database,
  personal: Lightbulb,
  conversation: MessageSquare,
}

const TYPE_ORDER: MemoryType[] = [
  'semantic',
  'episodic',
  'procedural',
  'project',
  'personal',
  'conversation',
]

const selectStyle: React.CSSProperties = {
  background: 'var(--bg-hover)',
  border: '1px solid var(--border-default)',
  color: 'var(--text-primary)',
}

function ErrorText(error: unknown, fallback: string): string {
  return isApiError(error) ? error.detail : fallback
}

export default function MemoryPage() {
  const [tab, setTab] = useState<Tab>('browse')
  const [memories, setMemories] = useState<Memory[]>([])
  const [projects, setProjects] = useState<Project[]>([])
  const [pending, setPending] = useState<Memory[]>([])
  const [contradictions, setContradictions] = useState<MemoryContradiction[]>([])

  const [query, setQuery] = useState('')
  const [debouncedQuery, setDebouncedQuery] = useState('')
  const [selectedType, setSelectedType] = useState<MemoryType | null>(null)
  const [selectedProjectId, setSelectedProjectId] = useState('')
  const [selectedScope, setSelectedScope] = useState('')
  const [selectedStatus, setSelectedStatus] = useState('active')

  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [auxError, setAuxError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const [showSettings, setShowSettings] = useState(false)
  const [showCreate, setShowCreate] = useState(false)
  const [editingMemory, setEditingMemory] = useState<Memory | null>(null)
  const [detailMemoryId, setDetailMemoryId] = useState<string | null>(null)
  const [detailVersion, setDetailVersion] = useState(0)

  const [busyId, setBusyId] = useState<string | null>(null)
  const [resolvingId, setResolvingId] = useState<string | null>(null)
  const [consolidating, setConsolidating] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [syncing, setSyncing] = useState(false)

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedQuery(query), 250)
    return () => clearTimeout(timer)
  }, [query])

  useEffect(() => {
    if (!notice) return
    const timer = setTimeout(() => setNotice(null), 4500)
    return () => clearTimeout(timer)
  }, [notice])

  const loadProjects = useCallback(async () => {
    try {
      setProjects(await api.projects.list())
    } catch {
      setProjects([])
    }
  }, [])

  const loadPending = useCallback(async () => {
    try {
      setPending(await api.memory.listPending())
      setAuxError(null)
    } catch (err) {
      setAuxError(ErrorText(err, 'Failed to load pending memories'))
    }
  }, [])

  const loadContradictions = useCallback(async () => {
    try {
      setContradictions(await api.memory.getContradictions())
      setAuxError(null)
    } catch (err) {
      setAuxError(ErrorText(err, 'Failed to load memory contradictions'))
    }
  }, [])

  const loadMemories = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const trimmed = debouncedQuery.trim()
      const statuses = selectedStatus
        ? [selectedStatus]
        : trimmed
          ? ALL_STATUSES
          : undefined
      const filters = {
        type: selectedType ?? undefined,
        projectId: selectedProjectId || undefined,
        scope: selectedScope || undefined,
        statuses,
        limit: 100,
      }
      const list = trimmed
        ? await api.memory.search(trimmed, filters)
        : await api.memory.list(filters)
      setMemories(list)
    } catch (err) {
      setError(ErrorText(err, 'Failed to load memories'))
    } finally {
      setLoading(false)
    }
  }, [
    debouncedQuery,
    selectedType,
    selectedProjectId,
    selectedScope,
    selectedStatus,
  ])

  useEffect(() => {
    void loadMemories()
  }, [loadMemories])

  useEffect(() => {
    void loadProjects()
    void loadPending()
    void loadContradictions()
  }, [loadProjects, loadPending, loadContradictions])

  const refreshAll = useCallback(async () => {
    await Promise.allSettled([
      loadMemories(),
      loadPending(),
      loadContradictions(),
    ])
  }, [loadMemories, loadPending, loadContradictions])

  const typeCounts = useMemo(() => {
    const counts: Record<string, number> = {}
    for (const memory of memories) {
      counts[memory.type] = (counts[memory.type] ?? 0) + 1
    }
    return counts
  }, [memories])

  const projectName = useCallback(
    (projectId?: string) => {
      if (!projectId) return null
      return (
        projects.find((project) => project.id === projectId)?.name ?? projectId
      )
    },
    [projects]
  )

  const hasActiveFilters =
    query.trim() !== '' ||
    selectedType !== null ||
    selectedProjectId !== '' ||
    selectedScope !== '' ||
    selectedStatus !== 'active'

  const clearFilters = () => {
    setQuery('')
    setSelectedType(null)
    setSelectedProjectId('')
    setSelectedScope('')
    setSelectedStatus('active')
  }

  const handleApprove = async (memory: Memory) => {
    setBusyId(memory.id)
    setError(null)
    try {
      await api.memory.approve(memory.id)
      setNotice('Memory approved')
      setDetailVersion((value) => value + 1)
      await refreshAll()
    } catch (err) {
      setError(ErrorText(err, 'Failed to approve memory'))
    } finally {
      setBusyId(null)
    }
  }

  const handleReject = async (memory: Memory) => {
    setBusyId(memory.id)
    setError(null)
    try {
      await api.memory.reject(memory.id)
      setNotice('Memory rejected')
      setDetailVersion((value) => value + 1)
      await refreshAll()
    } catch (err) {
      setError(ErrorText(err, 'Failed to reject memory'))
    } finally {
      setBusyId(null)
    }
  }

  const handleDelete = async (memory: Memory) => {
    if (
      typeof window !== 'undefined' &&
      !window.confirm('Delete this memory permanently? This cannot be undone.')
    ) {
      return
    }
    setBusyId(memory.id)
    setError(null)
    try {
      await api.memory.delete(memory.id)
      if (detailMemoryId === memory.id) setDetailMemoryId(null)
      setNotice('Memory deleted')
      await refreshAll()
    } catch (err) {
      setError(ErrorText(err, 'Failed to delete memory'))
    } finally {
      setBusyId(null)
    }
  }

  const handleSaved = async () => {
    setShowCreate(false)
    setEditingMemory(null)
    setDetailVersion((value) => value + 1)
    setNotice(editingMemory ? 'Memory updated' : 'Memory saved')
    await refreshAll()
  }

  const handleConsolidate = async () => {
    setConsolidating(true)
    setError(null)
    try {
      const report = await api.memory.consolidate(true)
      setNotice(
        `Consolidation complete: ${report.mergedIds.length} duplicate(s) merged, ` +
          `${report.contradictions.length} contradiction(s) checked, ` +
          `${report.outdatedIds.length} outdated.`
      )
      await refreshAll()
    } catch (err) {
      setError(ErrorText(err, 'Failed to consolidate memories'))
    } finally {
      setConsolidating(false)
    }
  }

  const handleExport = async () => {
    setExporting(true)
    setError(null)
    try {
      const data = await api.memory.exportData(false)
      const blob = new Blob([JSON.stringify(data, null, 2)], {
        type: 'application/json',
      })
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = `nexus-memory-export-${new Date()
        .toISOString()
        .slice(0, 10)}.json`
      document.body.appendChild(link)
      link.click()
      link.remove()
      URL.revokeObjectURL(url)
      setNotice('Memory export downloaded')
    } catch (err) {
      setError(ErrorText(err, 'Failed to export memories'))
    } finally {
      setExporting(false)
    }
  }

  const handleSyncProject = async () => {
    if (!selectedProjectId || syncing) return
    setSyncing(true)
    setError(null)
    try {
      const result = await api.memory.syncProject(selectedProjectId)
      const created = Array.isArray(result.created) ? result.created.length : 0
      const pendingCount = Array.isArray(result.pending)
        ? result.pending.length
        : 0
      setNotice(
        `Project knowledge synced: ${created} created, ${pendingCount} pending approval.`
      )
      await refreshAll()
    } catch (err) {
      setError(ErrorText(err, 'Failed to sync project knowledge'))
    } finally {
      setSyncing(false)
    }
  }

  const handleResolveContradiction = async (
    contradiction: MemoryContradiction,
    resolution: string
  ) => {
    setResolvingId(contradiction.relationshipId)
    setError(null)
    try {
      await api.memory.resolveContradiction(contradiction.relationshipId, resolution)
      setNotice(
        resolution === 'keep_both'
          ? 'Both memories kept and marked resolved'
          : 'Contradiction resolved'
      )
      setDetailVersion((value) => value + 1)
      await refreshAll()
    } catch (err) {
      setError(ErrorText(err, 'Failed to resolve contradiction'))
    } finally {
      setResolvingId(null)
    }
  }

  const renderTypeBadge = (type: string, small = false) => {
    const meta = memoryTypeMeta(type)
    return (
      <span
        className={`${small ? 'text-[10px]' : 'text-[10px]'} px-1.5 py-0.5 rounded`}
        style={{ background: `${meta.color}15`, color: meta.color }}
      >
        {meta.label}
      </span>
    )
  }

  const renderMemoryActions = (memory: Memory) => {
    const pendingApproval =
      memory.status === 'pending_approval' ||
      memory.approvalStatus === 'pending'
    const busy = busyId === memory.id
    return (
      <div className="flex items-center gap-1 flex-shrink-0">
        {pendingApproval && (
          <>
            <button
              type="button"
              title="Approve memory"
              aria-label="Approve memory"
              disabled={busy}
              onClick={() => void handleApprove(memory)}
              className="p-1.5 rounded-lg disabled:opacity-50"
              style={{
                background: 'rgba(52, 211, 153, 0.12)',
                border: '1px solid rgba(52, 211, 153, 0.25)',
                color: 'var(--accent-emerald)',
                cursor: 'pointer',
              }}
            >
              <CheckCircle2 size={12} />
            </button>
            <button
              type="button"
              title="Reject memory"
              aria-label="Reject memory"
              disabled={busy}
              onClick={() => void handleReject(memory)}
              className="p-1.5 rounded-lg disabled:opacity-50"
              style={{
                background: 'rgba(251, 113, 133, 0.1)',
                border: '1px solid rgba(251, 113, 133, 0.25)',
                color: 'var(--accent-rose)',
                cursor: 'pointer',
              }}
            >
              <XCircle size={12} />
            </button>
          </>
        )}
        <button
          type="button"
          title="View details and sources"
          aria-label="View details and sources"
          onClick={() => setDetailMemoryId(memory.id)}
          className="p-1.5 rounded-lg"
          style={{
            background: 'var(--bg-hover)',
            border: '1px solid var(--border-default)',
            color: 'var(--text-secondary)',
            cursor: 'pointer',
          }}
        >
          <Eye size={12} />
        </button>
        <button
          type="button"
          title="Edit memory"
          aria-label="Edit memory"
          onClick={() => setEditingMemory(memory)}
          className="p-1.5 rounded-lg"
          style={{
            background: 'var(--bg-hover)',
            border: '1px solid var(--border-default)',
            color: 'var(--text-secondary)',
            cursor: 'pointer',
          }}
        >
          <Pencil size={12} />
        </button>
        <button
          type="button"
          title="Delete memory"
          aria-label="Delete memory"
          disabled={busy}
          onClick={() => void handleDelete(memory)}
          className="p-1.5 rounded-lg disabled:opacity-50"
          style={{
            background: 'rgba(251, 113, 133, 0.1)',
            border: '1px solid rgba(251, 113, 133, 0.25)',
            color: 'var(--accent-rose)',
            cursor: 'pointer',
          }}
        >
          <Trash2 size={12} />
        </button>
      </div>
    )
  }

  const renderMemoryBody = (memory: Memory) => {
    const typeMeta = memoryTypeMeta(memory.type)
    const statusMeta = memoryStatusMeta(memory.status)
    const Icon = TYPE_ICONS[memory.type] ?? Brain
    const resolvedProject = projectName(memory.projectId)
    return (
      <div className="flex items-start gap-3">
        <div
          className="w-8 h-8 rounded-lg flex items-center justify-center flex-shrink-0"
          style={{
            background: `${typeMeta.color}15`,
            border: `1px solid ${typeMeta.color}20`,
          }}
        >
          <Icon size={14} style={{ color: typeMeta.color }} />
        </div>

        <div className="flex-1 min-w-0">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <p
                className="text-xs whitespace-pre-wrap break-words"
                style={{ color: 'var(--text-primary)' }}
              >
                {memory.content}
              </p>
              {memory.summary &&
                memory.summary.trim() &&
                memory.summary !== memory.content && (
                  <p
                    className="text-[11px] mt-1"
                    style={{ color: 'var(--text-muted)' }}
                  >
                    {memory.summary}
                  </p>
                )}
            </div>
            {renderMemoryActions(memory)}
          </div>

          <div className="flex items-center gap-2.5 mt-2 flex-wrap">
            {renderTypeBadge(memory.type)}
            <span
              className="text-[10px] px-1.5 py-0.5 rounded"
              style={{
                background: `${statusMeta.color}12`,
                color: statusMeta.color,
              }}
            >
              {statusMeta.label}
            </span>
            {memory.approvalStatus === 'pending' &&
              memory.status !== 'pending_approval' && (
                <span
                  className="text-[10px] px-1.5 py-0.5 rounded"
                  style={{ background: 'var(--bg-hover)', color: 'var(--accent-amber)' }}
                >
                  Pending approval
                </span>
              )}
            {resolvedProject && (
              <span
                className="text-[10px] px-1.5 py-0.5 rounded"
                style={{ background: 'var(--bg-hover)', color: 'var(--text-secondary)' }}
              >
                {resolvedProject}
              </span>
            )}
            <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
              scope: {memory.scope}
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

            {typeof memory.score === 'number' && (
              <span
                className="text-[10px]"
                style={{ color: 'var(--accent-indigo)' }}
                title={`semantic ${Math.round(
                  (memory.semanticScore ?? 0) * 100
                )}% · keyword ${Math.round((memory.keywordScore ?? 0) * 100)}%`}
              >
                match {(memory.score * 100).toFixed(0)}%
              </span>
            )}

            {(memory.sourcesCount ?? 0) > 0 && (
              <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                {memory.sourcesCount} source{memory.sourcesCount === 1 ? '' : 's'}
              </span>
            )}

            {memory.accessCount > 0 && (
              <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                accessed {memory.accessCount}x
              </span>
            )}

            <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
              {formatRelativeTime(memory.createdAt)}
            </span>
          </div>
        </div>
      </div>
    )
  }

  const tabs: Array<{ id: Tab; label: string; count: number; icon: typeof Database }> = [
    { id: 'browse', label: 'Memories', count: memories.length, icon: Database },
    {
      id: 'pending',
      label: 'Pending approvals',
      count: pending.length,
      icon: CheckCircle2,
    },
    {
      id: 'contradictions',
      label: 'Contradictions',
      count: contradictions.length,
      icon: AlertTriangle,
    },
  ]

  return (
    <div className="h-full flex flex-col gap-3">
      {/* Header */}
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div>
          <h1 className="text-heading" style={{ color: 'var(--text-primary)' }}>
            Memory Explorer
          </h1>
          <p className="text-caption mt-0.5">
            {memories.length} memories shown
            {pending.length > 0 ? ` · ${pending.length} awaiting approval` : ''}
            {contradictions.length > 0
              ? ` · ${contradictions.length} contradiction${
                  contradictions.length === 1 ? '' : 's'
                }`
              : ''}
          </p>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          <button
            type="button"
            onClick={() => void refreshAll()}
            title="Refresh"
            aria-label="Refresh memories"
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-secondary)',
              cursor: 'pointer',
            }}
          >
            <RefreshCw size={12} /> Refresh
          </button>
          <button
            type="button"
            onClick={() => void handleExport()}
            disabled={exporting}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs disabled:opacity-60"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-secondary)',
              cursor: 'pointer',
            }}
          >
            <Download size={12} /> {exporting ? 'Exporting...' : 'Export'}
          </button>
          <button
            type="button"
            onClick={() => setShowSettings((value) => !value)}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs"
            style={{
              background: showSettings ? 'var(--bg-active)' : 'var(--bg-hover)',
              border: `1px solid ${
                showSettings ? 'var(--border-active)' : 'var(--border-default)'
              }`,
              color: showSettings
                ? 'var(--text-primary)'
                : 'var(--text-secondary)',
              cursor: 'pointer',
            }}
          >
            <Settings2 size={12} /> Auto-memory settings
          </button>
          <button
            type="button"
            onClick={() => setShowCreate(true)}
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

      {error && (
        <ErrorBanner message={error} onRetry={() => void loadMemories()} />
      )}

      {notice && (
        <div
          className="text-xs px-3 py-2 rounded-lg flex items-center gap-2"
          style={{
            background: 'rgba(52, 211, 153, 0.1)',
            border: '1px solid rgba(52, 211, 153, 0.25)',
            color: 'var(--accent-emerald)',
          }}
        >
          <CheckCircle2 size={12} /> {notice}
        </div>
      )}

      {showSettings && (
        <div className="glass-panel p-4">
          <div className="flex items-start justify-between gap-3 mb-2">
            <div>
              <h3
                className="text-subheading"
                style={{ color: 'var(--text-primary)' }}
              >
                Auto-memory settings
              </h3>
              <p className="text-caption mt-0.5">
                Configure automatic capture, approval thresholds, and consolidation.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setShowSettings(false)}
              aria-label="Close auto-memory settings"
              style={{
                background: 'transparent',
                border: 'none',
                color: 'var(--text-muted)',
                cursor: 'pointer',
              }}
            >
              <X size={14} />
            </button>
          </div>
          <MemorySettingsPanel />
        </div>
      )}

      {/* Tabs */}
      <div
        className="flex items-center gap-1 flex-wrap"
        style={{ borderBottom: '1px solid var(--border-subtle)' }}
      >
        {tabs.map((tabItem) => {
          const Icon = tabItem.icon
          const active = tab === tabItem.id
          return (
            <button
              key={tabItem.id}
              type="button"
              onClick={() => setTab(tabItem.id)}
              className="flex items-center gap-1.5 px-3 py-2 text-xs transition-colors"
              style={{
                background: 'transparent',
                border: 'none',
                borderBottom: active
                  ? '2px solid var(--accent-indigo)'
                  : '2px solid transparent',
                color: active ? 'var(--text-primary)' : 'var(--text-muted)',
                cursor: 'pointer',
              }}
            >
              <Icon size={12} />
              {tabItem.label}
              <span
                className="text-[10px] px-1.5 py-0.5 rounded-full tabular-nums"
                style={{
                  background: active ? 'var(--bg-active)' : 'var(--bg-hover)',
                  color: 'var(--text-secondary)',
                }}
              >
                {tabItem.count}
              </span>
            </button>
          )
        })}
      </div>

      {tab === 'browse' && (
        <>
          {/* Memory type filter cards */}
          <div className="grid grid-cols-3 lg:grid-cols-6 gap-2">
            {TYPE_ORDER.map((type) => {
              const meta = memoryTypeMeta(type)
              const Icon = TYPE_ICONS[type]
              const isSelected = selectedType === type
              return (
                <motion.div
                  key={type}
                  onClick={() => setSelectedType(isSelected ? null : type)}
                  className="glass-panel p-3 cursor-pointer"
                  style={{
                    borderColor: isSelected
                      ? 'var(--border-active)'
                      : 'var(--border-default)',
                  }}
                  whileHover={{ scale: 1.02 }}
                >
                  <div className="flex items-center gap-2 mb-1">
                    <Icon size={14} style={{ color: meta.color }} />
                    <span
                      className="text-[10px] font-medium"
                      style={{ color: meta.color }}
                    >
                      {meta.label}
                    </span>
                  </div>
                  <p
                    className="text-lg font-semibold tabular-nums"
                    style={{ color: 'var(--text-primary)' }}
                  >
                    {typeCounts[type] ?? 0}
                  </p>
                </motion.div>
              )
            })}
          </div>

          {/* Search and filters */}
          <div className="glass-panel p-2.5 flex items-center gap-2 flex-wrap">
            <div
              className="flex items-center gap-2 px-3 py-1.5 rounded-lg flex-1 min-w-[180px]"
              style={{
                background: 'var(--bg-hover)',
                border: '1px solid var(--border-default)',
              }}
            >
              <Search size={14} style={{ color: 'var(--text-muted)' }} />
              <input
                type="text"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="Search memories (semantic + keyword)..."
                aria-label="Search memories"
                className="bg-transparent border-none outline-none text-xs w-full"
                style={{ color: 'var(--text-primary)' }}
              />
              {query && (
                <button
                  type="button"
                  onClick={() => setQuery('')}
                  aria-label="Clear search"
                  style={{
                    background: 'transparent',
                    border: 'none',
                    color: 'var(--text-muted)',
                    cursor: 'pointer',
                  }}
                >
                  <X size={12} />
                </button>
              )}
            </div>

            <select
              value={selectedProjectId}
              onChange={(event) => setSelectedProjectId(event.target.value)}
              aria-label="Filter by project"
              className="px-2.5 py-1.5 rounded-lg text-xs"
              style={selectStyle}
            >
              <option value="">All projects</option>
              {projects.map((project) => (
                <option key={project.id} value={project.id}>
                  {project.name}
                </option>
              ))}
            </select>

            <select
              value={selectedScope}
              onChange={(event) => setSelectedScope(event.target.value)}
              aria-label="Filter by scope"
              className="px-2.5 py-1.5 rounded-lg text-xs"
              style={selectStyle}
            >
              <option value="">All scopes</option>
              <option value="personal">Personal</option>
              <option value="project">Project</option>
              <option value="global">Global</option>
            </select>

            <select
              value={selectedStatus}
              onChange={(event) => setSelectedStatus(event.target.value)}
              aria-label="Filter by status"
              className="px-2.5 py-1.5 rounded-lg text-xs"
              style={selectStyle}
            >
              <option value="">All statuses</option>
              <option value="active">Active</option>
              <option value="pending_approval">Pending approval</option>
              <option value="outdated">Outdated</option>
              <option value="rejected">Rejected</option>
            </select>

            {selectedProjectId && (
              <button
                type="button"
                onClick={() => void handleSyncProject()}
                disabled={syncing}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs disabled:opacity-60"
                style={{
                  background: 'var(--bg-hover)',
                  border: '1px solid var(--border-default)',
                  color: 'var(--text-secondary)',
                  cursor: 'pointer',
                }}
              >
                <RefreshCw size={12} />{' '}
                {syncing ? 'Syncing...' : 'Sync project knowledge'}
              </button>
            )}

            <button
              type="button"
              onClick={() => void handleConsolidate()}
              disabled={consolidating}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs disabled:opacity-60"
              style={{
                background: 'var(--bg-hover)',
                border: '1px solid var(--border-default)',
                color: 'var(--text-secondary)',
                cursor: 'pointer',
              }}
            >
              <GitMerge size={12} />{' '}
              {consolidating ? 'Consolidating...' : 'Consolidate'}
            </button>

            {hasActiveFilters && (
              <button
                type="button"
                onClick={clearFilters}
                className="px-3 py-1.5 rounded-lg text-xs"
                style={{
                  background: 'transparent',
                  border: '1px solid var(--border-default)',
                  color: 'var(--text-muted)',
                  cursor: 'pointer',
                }}
              >
                Clear filters
              </button>
            )}
          </div>

          {/* Memory list */}
          <div className="flex-1 overflow-y-auto flex flex-col gap-2">
            {loading ? (
              <LoadingState label="Loading memories..." />
            ) : memories.length === 0 ? (
              <div className="flex-1 glass-panel">
                <EmptyState
                  title="No memories found"
                  description={
                    hasActiveFilters
                      ? 'Try clearing filters or using a different search query.'
                      : 'Store a memory or let Nexus extract one from your conversations and projects.'
                  }
                  icon={<Database size={18} />}
                />
              </div>
            ) : (
              memories.map((memory, index) => (
                <motion.div
                  key={memory.id}
                  className="glass-panel p-4"
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: Math.min(index, 8) * 0.03 }}
                  style={
                    memory.status === 'outdated' || memory.status === 'rejected'
                      ? { opacity: 0.72 }
                      : undefined
                  }
                >
                  {renderMemoryBody(memory)}
                </motion.div>
              ))
            )}
          </div>
        </>
      )}

      {tab === 'pending' && (
        <div className="flex-1 overflow-y-auto flex flex-col gap-2">
          {auxError && (
            <ErrorBanner
              message={auxError}
              onRetry={() => void loadPending()}
            />
          )}
          <div
            className="text-[11px] rounded-lg px-3 py-2"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-muted)',
            }}
          >
            Inferred high-importance memories wait here until you approve or
            reject them. You can edit a memory before approving it.
          </div>
          {pending.length === 0 ? (
            <div className="flex-1 glass-panel">
              <EmptyState
                title="No pending memories"
                description="Memories that need your approval will appear here."
                icon={<CheckCircle2 size={18} />}
              />
            </div>
          ) : (
            pending.map((memory) => (
              <motion.div
                key={memory.id}
                className="glass-panel p-4"
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
              >
                {renderMemoryBody(memory)}
              </motion.div>
            ))
          )}
        </div>
      )}

      {tab === 'contradictions' && (
        <div className="flex-1 overflow-y-auto flex flex-col gap-2">
          {auxError && (
            <ErrorBanner
              message={auxError}
              onRetry={() => void loadContradictions()}
            />
          )}
          <div
            className="text-[11px] rounded-lg px-3 py-2"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-muted)',
            }}
          >
            Important contradictions wait for your decision. Resolving preserves
            both records and their original sources, marks the superseded memory
            as outdated, and records the resolution.
          </div>
          {contradictions.length === 0 ? (
            <div className="flex-1 glass-panel">
              <EmptyState
                title="No unresolved contradictions"
                description="When Nexus detects conflicting important memories, they will appear here for resolution."
                icon={<AlertTriangle size={18} />}
              />
            </div>
          ) : (
            contradictions.map((contradiction) => {
              const resolving = resolvingId === contradiction.relationshipId
              return (
                <motion.div
                  key={contradiction.relationshipId}
                  className="glass-panel p-4"
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                >
                  <div className="flex items-center justify-between gap-2 flex-wrap mb-3">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span
                        className="text-[10px] px-1.5 py-0.5 rounded flex items-center gap-1"
                        style={{
                          background: 'rgba(251, 191, 36, 0.12)',
                          color: 'var(--accent-amber)',
                        }}
                      >
                        <AlertTriangle size={9} /> Contradiction
                      </span>
                      <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                        similarity {Math.round(contradiction.score * 100)}%
                      </span>
                      {contradiction.requiresUserResolution && (
                        <span
                          className="text-[10px] px-1.5 py-0.5 rounded"
                          style={{
                            background: 'rgba(251, 113, 133, 0.12)',
                            color: 'var(--accent-rose)',
                          }}
                        >
                          Needs your decision
                        </span>
                      )}
                    </div>
                    <span
                      className="text-[10px]"
                      style={{ color: 'var(--text-ghost)' }}
                    >
                      status: {contradiction.status}
                    </span>
                  </div>

                  <div className="grid md:grid-cols-2 gap-2">
                    <div
                      className="rounded-lg p-3"
                      style={{
                        background: 'var(--bg-hover)',
                        border: '1px solid var(--border-default)',
                      }}
                    >
                      <div className="flex items-center justify-between gap-2 mb-1.5">
                        <span
                          className="text-[10px] font-medium uppercase tracking-wider"
                          style={{ color: 'var(--text-ghost)' }}
                        >
                          First memory
                        </span>
                        {renderTypeBadge(contradiction.sourceType)}
                      </div>
                      <p
                        className="text-xs whitespace-pre-wrap break-words"
                        style={{ color: 'var(--text-primary)' }}
                      >
                        {contradiction.sourceContent}
                      </p>
                    </div>
                    <div
                      className="rounded-lg p-3"
                      style={{
                        background: 'var(--bg-hover)',
                        border: '1px solid var(--border-default)',
                      }}
                    >
                      <div className="flex items-center justify-between gap-2 mb-1.5">
                        <span
                          className="text-[10px] font-medium uppercase tracking-wider"
                          style={{ color: 'var(--text-ghost)' }}
                        >
                          Second memory
                        </span>
                        {renderTypeBadge(contradiction.targetType)}
                      </div>
                      <p
                        className="text-xs whitespace-pre-wrap break-words"
                        style={{ color: 'var(--text-primary)' }}
                      >
                        {contradiction.targetContent}
                      </p>
                    </div>
                  </div>

                  {contradiction.rationale && (
                    <p
                      className="text-[11px] mt-2"
                      style={{ color: 'var(--text-muted)' }}
                    >
                      {contradiction.rationale}
                    </p>
                  )}

                  <div className="flex items-center gap-2 mt-3 flex-wrap">
                    <button
                      type="button"
                      disabled={resolving}
                      onClick={() =>
                        void handleResolveContradiction(
                          contradiction,
                          'keep_source'
                        )
                      }
                      className="px-3 py-1.5 rounded-lg text-xs disabled:opacity-60"
                      style={{
                        background: 'var(--bg-active)',
                        border: '1px solid var(--border-active)',
                        color: 'var(--text-primary)',
                        cursor: 'pointer',
                      }}
                    >
                      Keep first (mark second outdated)
                    </button>
                    <button
                      type="button"
                      disabled={resolving}
                      onClick={() =>
                        void handleResolveContradiction(
                          contradiction,
                          'keep_target'
                        )
                      }
                      className="px-3 py-1.5 rounded-lg text-xs disabled:opacity-60"
                      style={{
                        background: 'var(--bg-active)',
                        border: '1px solid var(--border-active)',
                        color: 'var(--text-primary)',
                        cursor: 'pointer',
                      }}
                    >
                      Keep second (mark first outdated)
                    </button>
                    <button
                      type="button"
                      disabled={resolving}
                      onClick={() =>
                        void handleResolveContradiction(
                          contradiction,
                          'keep_both'
                        )
                      }
                      className="px-3 py-1.5 rounded-lg text-xs disabled:opacity-60"
                      style={{
                        background: 'var(--bg-hover)',
                        border: '1px solid var(--border-default)',
                        color: 'var(--text-secondary)',
                        cursor: 'pointer',
                      }}
                    >
                      Keep both
                    </button>
                    <button
                      type="button"
                      onClick={() => setDetailMemoryId(contradiction.sourceMemoryId)}
                      className="px-3 py-1.5 rounded-lg text-xs"
                      style={{
                        background: 'transparent',
                        border: '1px solid var(--border-default)',
                        color: 'var(--text-muted)',
                        cursor: 'pointer',
                      }}
                    >
                      Inspect sources
                    </button>
                  </div>
                </motion.div>
              )
            })
          )}
        </div>
      )}

      <MemoryDetailDrawer
        memoryId={detailMemoryId}
        version={detailVersion}
        projects={projects}
        busyId={busyId}
        onClose={() => setDetailMemoryId(null)}
        onEdit={(memory) => setEditingMemory(memory)}
        onDelete={(memory) => void handleDelete(memory)}
        onApprove={(memory) => void handleApprove(memory)}
        onReject={(memory) => void handleReject(memory)}
        onOpenMemory={(memoryId) => setDetailMemoryId(memoryId)}
      />

      {showCreate && (
        <MemoryFormModal
          mode="create"
          projects={projects}
          onClose={() => setShowCreate(false)}
          onSaved={() => void handleSaved()}
        />
      )}

      {editingMemory && (
        <MemoryFormModal
          mode="edit"
          memory={editingMemory}
          projects={projects}
          onClose={() => setEditingMemory(null)}
          onSaved={() => void handleSaved()}
        />
      )}
    </div>
  )
}
