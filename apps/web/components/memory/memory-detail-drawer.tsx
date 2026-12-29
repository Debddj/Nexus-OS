'use client'

import { useCallback, useEffect, useState } from 'react'
import {
  CheckCircle2,
  Clock,
  Link2,
  Pencil,
  Trash2,
  X,
  XCircle,
} from 'lucide-react'
import { api, isApiError } from '@/services/api'
import { ErrorBanner, LoadingState } from '@/components/ui/async-state'
import { formatRelativeTime } from '@/lib/utils'
import { memoryStatusMeta, memoryTypeMeta } from '@/components/memory/memory-constants'
import type { Memory, Project } from '@/types'

interface MemoryDetailDrawerProps {
  memoryId: string | null
  version: number
  projects: Project[]
  busyId?: string | null
  onClose: () => void
  onEdit: (memory: Memory) => void
  onDelete: (memory: Memory) => void
  onApprove: (memory: Memory) => void
  onReject: (memory: Memory) => void
  onOpenMemory: (memoryId: string) => void
}

function SectionTitle({ children }: { children: React.ReactNode }) {
  return (
    <h4
      className="text-[10px] font-semibold uppercase tracking-wider mb-1.5"
      style={{ color: 'var(--text-ghost)' }}
    >
      {children}
    </h4>
  )
}

export function MemoryDetailDrawer({
  memoryId,
  version,
  projects,
  busyId,
  onClose,
  onEdit,
  onDelete,
  onApprove,
  onReject,
  onOpenMemory,
}: MemoryDetailDrawerProps) {
  const [memory, setMemory] = useState<Memory | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const loadMemory = useCallback(async () => {
    if (!memoryId) return
    setLoading(true)
    setError(null)
    try {
      setMemory(await api.memory.get(memoryId))
    } catch (err) {
      setMemory(null)
      setError(isApiError(err) ? err.detail : 'Failed to load memory details')
    } finally {
      setLoading(false)
    }
  }, [memoryId])

  useEffect(() => {
    if (!memoryId) {
      setMemory(null)
      return
    }
    void loadMemory()
  }, [memoryId, version, loadMemory])

  useEffect(() => {
    if (!memoryId) return
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', handleKey)
    return () => window.removeEventListener('keydown', handleKey)
  }, [memoryId, onClose])

  if (!memoryId) return null

  const typeMeta = memoryTypeMeta(memory?.type)
  const statusMeta = memoryStatusMeta(memory?.status)
  const projectName = memory?.projectId
    ? projects.find((project) => project.id === memory.projectId)?.name ?? memory.projectId
    : null
  const busy = memory ? busyId === memory.id : false
  const isPending = memory
    ? memory.status === 'pending_approval' || memory.approvalStatus === 'pending'
    : false

  return (
    <div
      className="fixed inset-0 z-40"
      style={{ background: 'rgba(0, 0, 0, 0.35)' }}
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose()
      }}
    >
      <aside
        role="dialog"
        aria-modal="true"
        aria-label="Memory details"
        className="absolute right-0 top-0 h-full w-full max-w-xl glass-panel overflow-y-auto p-5"
        style={{ borderRadius: 'var(--radius-lg) 0 0 var(--radius-lg)' }}
      >
        <div className="flex items-start justify-between gap-3 mb-4">
          <div>
            <h2 className="text-subheading" style={{ color: 'var(--text-primary)' }}>
              Memory Details
            </h2>
            {memory && (
              <div className="flex items-center gap-2 mt-1 flex-wrap">
                <span
                  className="text-[10px] px-1.5 py-0.5 rounded"
                  style={{
                    background: `${typeMeta.color}15`,
                    color: typeMeta.color,
                  }}
                >
                  {typeMeta.label}
                </span>
                <span
                  className="text-[10px] px-1.5 py-0.5 rounded"
                  style={{
                    background: `${statusMeta.color}15`,
                    color: statusMeta.color,
                  }}
                >
                  {statusMeta.label}
                </span>
                {memory.approvalStatus && memory.approvalStatus !== 'approved' && (
                  <span
                    className="text-[10px] px-1.5 py-0.5 rounded"
                    style={{ background: 'var(--bg-hover)', color: 'var(--text-muted)' }}
                  >
                    approval: {memory.approvalStatus}
                  </span>
                )}
              </div>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close details"
            style={{
              background: 'transparent',
              border: 'none',
              color: 'var(--text-muted)',
              cursor: 'pointer',
            }}
          >
            <X size={16} />
          </button>
        </div>

        {error && <ErrorBanner message={error} onRetry={() => void loadMemory()} />}

        {loading && !memory ? (
          <LoadingState label="Loading memory details..." />
        ) : memory ? (
          <div className="space-y-5">
            <div className="flex items-center gap-2 flex-wrap">
              {isPending && (
                <>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onApprove(memory)}
                    className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium disabled:opacity-60"
                    style={{
                      background: 'rgba(52, 211, 153, 0.15)',
                      border: '1px solid rgba(52, 211, 153, 0.3)',
                      color: 'var(--accent-emerald)',
                      cursor: 'pointer',
                    }}
                  >
                    <CheckCircle2 size={12} /> Approve
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onReject(memory)}
                    className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium disabled:opacity-60"
                    style={{
                      background: 'rgba(251, 113, 133, 0.12)',
                      border: '1px solid rgba(251, 113, 133, 0.3)',
                      color: 'var(--accent-rose)',
                      cursor: 'pointer',
                    }}
                  >
                    <XCircle size={12} /> Reject
                  </button>
                </>
              )}
              <button
                type="button"
                onClick={() => onEdit(memory)}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs"
                style={{
                  background: 'var(--bg-hover)',
                  border: '1px solid var(--border-default)',
                  color: 'var(--text-secondary)',
                  cursor: 'pointer',
                }}
              >
                <Pencil size={12} /> Edit
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => onDelete(memory)}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs disabled:opacity-60"
                style={{
                  background: 'rgba(251, 113, 133, 0.12)',
                  border: '1px solid rgba(251, 113, 133, 0.3)',
                  color: 'var(--accent-rose)',
                  cursor: 'pointer',
                }}
              >
                <Trash2 size={12} /> Delete
              </button>
            </div>

            <div>
              <SectionTitle>Content</SectionTitle>
              <p
                className="text-xs whitespace-pre-wrap break-words"
                style={{ color: 'var(--text-primary)' }}
              >
                {memory.content}
              </p>
              {memory.summary && memory.summary !== memory.content && (
                <p
                  className="text-[11px] mt-1.5"
                  style={{ color: 'var(--text-muted)' }}
                >
                  Summary: {memory.summary}
                </p>
              )}
            </div>

            <div className="grid grid-cols-2 gap-3 text-[11px]">
              <div>
                <SectionTitle>Source</SectionTitle>
                <p style={{ color: 'var(--text-secondary)' }}>
                  {memory.sourceType}
                  {memory.sourceId ? ` · ${memory.sourceId}` : ''}
                </p>
              </div>
              <div>
                <SectionTitle>Project</SectionTitle>
                <p style={{ color: 'var(--text-secondary)' }}>
                  {projectName ?? 'None'}
                </p>
              </div>
              <div>
                <SectionTitle>Scope</SectionTitle>
                <p style={{ color: 'var(--text-secondary)' }}>{memory.scope}</p>
              </div>
              <div>
                <SectionTitle>Importance / Confidence</SectionTitle>
                <p style={{ color: 'var(--text-secondary)' }}>
                  {Math.round(memory.importance * 100)}% /{' '}
                  {Math.round(memory.confidence * 100)}%
                </p>
              </div>
              <div>
                <SectionTitle>Created</SectionTitle>
                <p style={{ color: 'var(--text-secondary)' }}>
                  {formatRelativeTime(memory.createdAt)}
                </p>
              </div>
              <div>
                <SectionTitle>Last updated</SectionTitle>
                <p style={{ color: 'var(--text-secondary)' }}>
                  {formatRelativeTime(memory.updatedAt)}
                </p>
              </div>
              <div>
                <SectionTitle>Access count</SectionTitle>
                <p style={{ color: 'var(--text-secondary)' }}>
                  {memory.accessCount}
                  {memory.lastAccessedAt
                    ? ` · last ${formatRelativeTime(memory.lastAccessedAt)}`
                    : ''}
                </p>
              </div>
              <div>
                <SectionTitle>Expiration</SectionTitle>
                <p style={{ color: 'var(--text-secondary)' }}>
                  {memory.expirationAt
                    ? new Date(memory.expirationAt).toLocaleString()
                    : 'Never'}
                </p>
              </div>
            </div>

            {memory.tags.length > 0 && (
              <div>
                <SectionTitle>Tags</SectionTitle>
                <div className="flex flex-wrap gap-1.5">
                  {memory.tags.map((tag) => (
                    <span
                      key={tag}
                      className="text-[10px] px-1.5 py-0.5 rounded"
                      style={{ background: 'var(--bg-hover)', color: 'var(--text-secondary)' }}
                    >
                      {tag}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {(Object.keys(memory.structuredData ?? {}).length > 0 ||
              Object.keys(memory.metadata ?? {}).length > 0) && (
              <div>
                <SectionTitle>Structured data &amp; metadata</SectionTitle>
                <pre
                  className="text-[10px] p-3 rounded-lg overflow-auto max-h-48"
                  style={{
                    background: 'var(--bg-hover)',
                    border: '1px solid var(--border-default)',
                    color: 'var(--text-secondary)',
                    fontFamily: 'var(--font-mono)',
                  }}
                >
                  {JSON.stringify(
                    {
                      structured_data: memory.structuredData,
                      metadata: memory.metadata,
                    },
                    null,
                    2
                  )}
                </pre>
              </div>
            )}

            <div>
              <SectionTitle>Sources ({memory.sources?.length ?? 0})</SectionTitle>
              {memory.sources && memory.sources.length > 0 ? (
                <div className="space-y-2">
                  {memory.sources.map((source) => (
                    <div
                      key={source.id}
                      className="rounded-lg p-2.5 text-[11px]"
                      style={{
                        background: 'var(--bg-hover)',
                        border: '1px solid var(--border-default)',
                      }}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span style={{ color: 'var(--text-primary)' }}>
                          {source.title || source.sourceType}
                        </span>
                        <span style={{ color: 'var(--text-ghost)' }}>
                          {source.sourceType}
                          {source.occurredAt
                            ? ` · ${formatRelativeTime(source.occurredAt)}`
                            : ''}
                        </span>
                      </div>
                      {source.excerpt && (
                        <p className="mt-1" style={{ color: 'var(--text-muted)' }}>
                          {source.excerpt}
                        </p>
                      )}
                      {source.sourceId && (
                        <p
                          className="mt-1 text-[10px]"
                          style={{ color: 'var(--text-ghost)', fontFamily: 'var(--font-mono)' }}
                        >
                          {source.sourceId}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-[11px]" style={{ color: 'var(--text-ghost)' }}>
                  No additional sources recorded.
                </p>
              )}
            </div>

            <div>
              <SectionTitle>
                Relationships ({memory.relationships?.length ?? 0})
              </SectionTitle>
              {memory.relationships && memory.relationships.length > 0 ? (
                <div className="space-y-2">
                  {memory.relationships.map((relationship) => {
                    const relatedId =
                      relationship.sourceMemoryId === memory.id
                        ? relationship.targetMemoryId
                        : relationship.sourceMemoryId
                    return (
                      <div
                        key={relationship.id}
                        className="rounded-lg p-2.5 text-[11px]"
                        style={{
                          background: 'var(--bg-hover)',
                          border: '1px solid var(--border-default)',
                        }}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span
                            className="flex items-center gap-1"
                            style={{ color: 'var(--text-primary)' }}
                          >
                            <Link2 size={10} />
                            {relationship.relationshipType}
                          </span>
                          <span style={{ color: 'var(--text-ghost)' }}>
                            {relationship.status} ·{' '}
                            {Math.round(relationship.confidence * 100)}%
                          </span>
                        </div>
                        {relationship.rationale && (
                          <p className="mt-1" style={{ color: 'var(--text-muted)' }}>
                            {relationship.rationale}
                          </p>
                        )}
                        {relatedId && relatedId !== memory.id && (
                          <button
                            type="button"
                            onClick={() => onOpenMemory(relatedId)}
                            className="mt-1 text-[10px] underline"
                            style={{
                              background: 'transparent',
                              border: 'none',
                              color: 'var(--accent-indigo)',
                              cursor: 'pointer',
                              padding: 0,
                              fontFamily: 'var(--font-mono)',
                            }}
                          >
                            Open related memory
                          </button>
                        )}
                      </div>
                    )
                  })}
                </div>
              ) : (
                <p className="text-[11px]" style={{ color: 'var(--text-ghost)' }}>
                  No relationships recorded.
                </p>
              )}
            </div>

            <div>
              <SectionTitle>
                Access history ({memory.accessLogs?.length ?? 0})
              </SectionTitle>
              {memory.accessLogs && memory.accessLogs.length > 0 ? (
                <div className="space-y-1.5">
                  {memory.accessLogs.map((log) => (
                    <div
                      key={log.id}
                      className="flex items-center justify-between gap-2 text-[11px] rounded-lg px-2.5 py-1.5"
                      style={{ background: 'var(--bg-hover)' }}
                    >
                      <span
                        className="flex items-center gap-1.5 min-w-0"
                        style={{ color: 'var(--text-secondary)' }}
                      >
                        <Clock size={10} />
                        <span className="truncate">
                          {log.accessType}
                          {log.query ? `: "${log.query}"` : ''}
                        </span>
                      </span>
                      <span style={{ color: 'var(--text-ghost)' }}>
                        {log.score != null ? `${Math.round(log.score * 100)}% · ` : ''}
                        {log.accessedAt ? formatRelativeTime(log.accessedAt) : ''}
                      </span>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-[11px]" style={{ color: 'var(--text-ghost)' }}>
                  No retrieval or maintenance access recorded yet.
                </p>
              )}
            </div>
          </div>
        ) : null}
      </aside>
    </div>
  )
}

export default MemoryDetailDrawer
