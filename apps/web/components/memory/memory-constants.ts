import type { MemoryType } from '@/types'

export const MEMORY_TYPE_META: Record<
  MemoryType,
  { label: string; color: string }
> = {
  semantic: { label: 'Semantic', color: 'var(--accent-indigo)' },
  episodic: { label: 'Episodic', color: 'var(--accent-cyan)' },
  procedural: { label: 'Procedural', color: 'var(--accent-emerald)' },
  project: { label: 'Project', color: 'var(--accent-amber)' },
  personal: { label: 'Personal', color: 'var(--accent-purple)' },
  conversation: { label: 'Conversation', color: 'var(--accent-rose)' },
}

export const MEMORY_STATUS_META: Record<string, { label: string; color: string }> = {
  active: { label: 'Active', color: 'var(--accent-emerald)' },
  pending_approval: { label: 'Pending approval', color: 'var(--accent-amber)' },
  outdated: { label: 'Outdated', color: 'var(--text-muted)' },
  rejected: { label: 'Rejected', color: 'var(--accent-rose)' },
  archived: { label: 'Archived', color: 'var(--text-muted)' },
}

export function memoryTypeMeta(type: string | undefined): { label: string; color: string } {
  return (
    MEMORY_TYPE_META[(type || 'semantic') as MemoryType] ?? MEMORY_TYPE_META.semantic
  )
}

export function memoryStatusMeta(status: string | undefined): {
  label: string
  color: string
} {
  return (
    MEMORY_STATUS_META[status || 'active'] ?? {
      label: status || 'Unknown',
      color: 'var(--text-muted)',
    }
  )
}
