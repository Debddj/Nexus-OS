'use client'

import { useEffect, useState } from 'react'
import { Save, X } from 'lucide-react'
import { api, isApiError } from '@/services/api'
import { ErrorBanner } from '@/components/ui/async-state'
import type { Memory, MemoryType, Project } from '@/types'

const memoryTypeOptions: Array<{ value: MemoryType; label: string }> = [
  { value: 'semantic', label: 'Semantic' },
  { value: 'episodic', label: 'Episodic' },
  { value: 'procedural', label: 'Procedural' },
  { value: 'project', label: 'Project' },
  { value: 'personal', label: 'Personal' },
  { value: 'conversation', label: 'Conversation' },
]

const statusOptions = [
  { value: 'active', label: 'Active' },
  { value: 'pending_approval', label: 'Pending approval' },
  { value: 'outdated', label: 'Outdated' },
  { value: 'rejected', label: 'Rejected' },
]

const inputStyle: React.CSSProperties = {
  background: 'var(--bg-hover)',
  border: '1px solid var(--border-default)',
  color: 'var(--text-primary)',
}

interface MemoryFormModalProps {
  mode: 'create' | 'edit'
  memory?: Memory | null
  projects: Project[]
  onClose: () => void
  onSaved: (memory: Memory) => void
}

export function MemoryFormModal({
  mode,
  memory,
  projects,
  onClose,
  onSaved,
}: MemoryFormModalProps) {
  const [content, setContent] = useState(memory?.content ?? '')
  const [memoryType, setMemoryType] = useState<MemoryType>(memory?.type ?? 'semantic')
  const [tags, setTags] = useState((memory?.tags ?? []).join(', '))
  const [projectId, setProjectId] = useState(memory?.projectId ?? '')
  const [scope, setScope] = useState(memory?.scope ?? '')
  const [importance, setImportance] = useState(memory?.importance ?? 0.5)
  const [confidence, setConfidence] = useState(memory?.confidence ?? 0.8)
  const [summary, setSummary] = useState(memory?.summary ?? '')
  const [status, setStatus] = useState(memory?.status ?? 'active')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', handleKey)
    return () => window.removeEventListener('keydown', handleKey)
  }, [onClose])

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!content.trim() || saving) return
    setSaving(true)
    setError(null)
    const parsedTags = Array.from(
      new Set(
        tags
          .split(',')
          .map((tag) => tag.trim())
          .filter(Boolean)
      )
    )
    try {
      let saved: Memory
      if (mode === 'edit' && memory) {
        saved = await api.memory.update(memory.id, {
          content: content.trim(),
          type: memoryType,
          tags: parsedTags,
          projectId: projectId || null,
          scope: scope || memory.scope,
          importance,
          confidence,
          summary: summary.trim(),
          status,
        })
      } else {
        saved = await api.memory.create(content.trim(), memoryType, parsedTags, {
          projectId: projectId || undefined,
          scope: scope || undefined,
          importance,
          confidence,
          summary: summary.trim(),
        })
      }
      onSaved(saved)
    } catch (err) {
      setError(isApiError(err) ? err.detail : `Failed to ${mode} memory`)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      style={{ background: 'rgba(0, 0, 0, 0.55)' }}
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose()
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={mode === 'edit' ? 'Edit memory' : 'Add memory'}
        className="glass-panel w-full max-w-xl p-5 max-h-[90vh] overflow-y-auto"
      >
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-subheading" style={{ color: 'var(--text-primary)' }}>
            {mode === 'edit' ? 'Edit Memory' : 'Add Memory'}
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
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

        {error && (
          <div className="mb-3">
            <ErrorBanner message={error} />
          </div>
        )}

        <form onSubmit={(event) => void handleSubmit(event)} className="space-y-3">
          <div>
            <label
              htmlFor="memory-form-content"
              className="text-xs font-medium block mb-1"
              style={{ color: 'var(--text-secondary)' }}
            >
              Content
            </label>
            <textarea
              id="memory-form-content"
              value={content}
              onChange={(event) => setContent(event.target.value)}
              rows={4}
              required
              placeholder="What should Nexus remember?"
              className="w-full px-3 py-2 rounded-lg text-xs resize-y"
              style={inputStyle}
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label
                htmlFor="memory-form-type"
                className="text-xs font-medium block mb-1"
                style={{ color: 'var(--text-secondary)' }}
              >
                Category
              </label>
              <select
                id="memory-form-type"
                value={memoryType}
                onChange={(event) => setMemoryType(event.target.value as MemoryType)}
                className="w-full px-3 py-2 rounded-lg text-xs"
                style={inputStyle}
              >
                {memoryTypeOptions.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label
                htmlFor="memory-form-project"
                className="text-xs font-medium block mb-1"
                style={{ color: 'var(--text-secondary)' }}
              >
                Project
              </label>
              <select
                id="memory-form-project"
                value={projectId}
                onChange={(event) => setProjectId(event.target.value)}
                className="w-full px-3 py-2 rounded-lg text-xs"
                style={inputStyle}
              >
                <option value="">No project</option>
                {projects.map((project) => (
                  <option key={project.id} value={project.id}>
                    {project.name}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label
                htmlFor="memory-form-scope"
                className="text-xs font-medium block mb-1"
                style={{ color: 'var(--text-secondary)' }}
              >
                Scope
              </label>
              <select
                id="memory-form-scope"
                value={scope}
                onChange={(event) => setScope(event.target.value)}
                className="w-full px-3 py-2 rounded-lg text-xs"
                style={inputStyle}
              >
                {mode === 'create' && <option value="">Auto</option>}
                <option value="personal">Personal</option>
                <option value="project">Project</option>
                <option value="global">Global (shared, read-only)</option>
              </select>
            </div>
            <div>
              <label
                htmlFor="memory-form-status"
                className="text-xs font-medium block mb-1"
                style={{ color: 'var(--text-secondary)' }}
              >
                Status
              </label>
              <select
                id="memory-form-status"
                value={status}
                onChange={(event) => setStatus(event.target.value)}
                disabled={mode === 'create'}
                className="w-full px-3 py-2 rounded-lg text-xs disabled:opacity-60"
                style={inputStyle}
              >
                {statusOptions.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div>
            <label
              htmlFor="memory-form-tags"
              className="text-xs font-medium block mb-1"
              style={{ color: 'var(--text-secondary)' }}
            >
              Tags (comma separated)
            </label>
            <input
              id="memory-form-tags"
              type="text"
              value={tags}
              onChange={(event) => setTags(event.target.value)}
              placeholder="preferences, architecture"
              className="w-full px-3 py-2 rounded-lg text-xs"
              style={inputStyle}
            />
          </div>

          <div>
            <label
              htmlFor="memory-form-summary"
              className="text-xs font-medium block mb-1"
              style={{ color: 'var(--text-secondary)' }}
            >
              Summary (optional)
            </label>
            <input
              id="memory-form-summary"
              type="text"
              value={summary}
              onChange={(event) => setSummary(event.target.value)}
              placeholder="Short summary used in context"
              className="w-full px-3 py-2 rounded-lg text-xs"
              style={inputStyle}
            />
          </div>

          <div className="grid grid-cols-2 gap-4">
            <div>
              <label
                htmlFor="memory-form-importance"
                className="text-xs font-medium block mb-1"
                style={{ color: 'var(--text-secondary)' }}
              >
                Importance ({Math.round(importance * 100)}%)
              </label>
              <input
                id="memory-form-importance"
                type="range"
                min={0}
                max={1}
                step={0.05}
                value={importance}
                onChange={(event) => setImportance(Number(event.target.value))}
                className="w-full"
                style={{ accentColor: 'var(--accent-indigo)' }}
              />
            </div>
            <div>
              <label
                htmlFor="memory-form-confidence"
                className="text-xs font-medium block mb-1"
                style={{ color: 'var(--text-secondary)' }}
              >
                Confidence ({Math.round(confidence * 100)}%)
              </label>
              <input
                id="memory-form-confidence"
                type="range"
                min={0}
                max={1}
                step={0.05}
                value={confidence}
                onChange={(event) => setConfidence(Number(event.target.value))}
                className="w-full"
                style={{ accentColor: 'var(--accent-indigo)' }}
              />
            </div>
          </div>

          {memoryType === 'procedural' && (
            <p
              className="text-[11px] rounded-lg px-3 py-2"
              style={{
                background: 'var(--bg-hover)',
                color: 'var(--text-muted)',
                border: '1px solid var(--border-default)',
              }}
            >
              Procedural memories are reserved for tested instructions and proven
              successful workflows with verification evidence.
            </p>
          )}

          <div className="flex items-center justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="px-3 py-2 rounded-lg text-xs"
              style={{
                background: 'var(--bg-hover)',
                border: '1px solid var(--border-default)',
                color: 'var(--text-secondary)',
                cursor: 'pointer',
              }}
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving || !content.trim()}
              className="flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-medium disabled:opacity-60"
              style={{
                background: 'var(--accent-indigo)',
                color: '#fff',
                border: 'none',
                cursor: saving ? 'wait' : 'pointer',
              }}
            >
              <Save size={12} />
              {saving ? 'Saving...' : mode === 'edit' ? 'Save Changes' : 'Save Memory'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}

export default MemoryFormModal
