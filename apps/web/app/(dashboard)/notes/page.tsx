'use client'

import { useCallback, useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import { FileText, Pin, Plus, Search, X } from 'lucide-react'
import { api, isApiError } from '@/services/api'
import { EmptyState, ErrorBanner, LoadingState } from '@/components/ui/async-state'
import { formatRelativeTime } from '@/lib/utils'
import type { Note } from '@/types'

export default function NotesPage() {
  const [notes, setNotes] = useState<Note[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [searchQuery, setSearchQuery] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [showCreate, setShowCreate] = useState(false)
  const [newTitle, setNewTitle] = useState('')
  const [newContent, setNewContent] = useState('')
  const [creating, setCreating] = useState(false)

  const loadNotes = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const list = await api.notes.list()
      setNotes(list)
      if (!selectedId && list.length > 0) {
        setSelectedId(list[0].id)
      }
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to load notes')
    } finally {
      setLoading(false)
    }
  }, [selectedId])

  useEffect(() => {
    void loadNotes()
  }, [loadNotes])

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newTitle.trim() || creating) return
    setCreating(true)
    setError(null)
    try {
      const created = await api.notes.create({
        title: newTitle.trim(),
        content: newContent,
      })
      setNotes((prev) => [created, ...prev])
      setSelectedId(created.id)
      setNewTitle('')
      setNewContent('')
      setShowCreate(false)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to create note')
    } finally {
      setCreating(false)
    }
  }

  const filteredNotes = notes.filter((n) => {
    if (!searchQuery.trim()) return true
    const q = searchQuery.toLowerCase()
    return n.title.toLowerCase().includes(q) || n.content.toLowerCase().includes(q)
  })
  const selectedNote = filteredNotes.find((n) => n.id === selectedId) || filteredNotes[0]

  return (
    <div className="h-full flex gap-0.5">
      {/* Note list */}
      <div
        className="w-72 glass-panel p-3 flex flex-col overflow-hidden"
        style={{ borderRadius: 'var(--radius-lg) 0 0 var(--radius-lg)' }}
      >
        <div className="flex items-center justify-between mb-3">
          <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
            Notes
          </span>
          <button
            onClick={() => setShowCreate((v) => !v)}
            style={{
              background: 'transparent',
              border: 'none',
              cursor: 'pointer',
              color: 'var(--text-muted)',
            }}
            title="New note"
          >
            <Plus size={14} />
          </button>
        </div>

        <div
          className="flex items-center gap-2 px-2 py-1.5 rounded-lg mb-3"
          style={{ background: 'var(--bg-hover)', border: '1px solid var(--border-default)' }}
        >
          <Search size={12} style={{ color: 'var(--text-ghost)' }} />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search notes..."
            className="bg-transparent border-none outline-none text-xs flex-1"
            style={{ color: 'var(--text-primary)' }}
          />
        </div>

        <div className="flex-1 overflow-y-auto flex flex-col gap-1">
          {loading ? (
            <LoadingState label="Loading notes..." />
          ) : filteredNotes.length === 0 ? (
            <EmptyState
              title="No notes yet"
              description="Create a markdown note to store project knowledge."
              icon={<FileText size={16} />}
            />
          ) : (
            filteredNotes.map((note) => (
              <button
                key={note.id}
                onClick={() => setSelectedId(note.id)}
                className="text-left p-3 rounded-lg transition-colors"
                style={{
                  background: selectedNote?.id === note.id ? 'var(--bg-active)' : 'transparent',
                  border: 'none',
                  cursor: 'pointer',
                }}
              >
                <div className="flex items-center gap-1 mb-1">
                  {note.isPinned && <Pin size={10} style={{ color: 'var(--accent-amber)' }} />}
                  <p className="text-xs font-medium truncate" style={{ color: 'var(--text-primary)' }}>
                    {note.title}
                  </p>
                </div>
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                    {formatRelativeTime(note.updatedAt)}
                  </span>
                  {note.tags.map((tag) => (
                    <span
                      key={tag}
                      className="text-[9px] px-1 rounded"
                      style={{ background: 'var(--bg-hover)', color: 'var(--text-ghost)' }}
                    >
                      {tag}
                    </span>
                  ))}
                </div>
              </button>
            ))
          )}
        </div>
      </div>

      {/* Viewer / Creator */}
      <div
        className="flex-1 glass-panel p-6 overflow-y-auto flex flex-col gap-4"
        style={{ borderRadius: '0 var(--radius-lg) var(--radius-lg) 0' }}
      >
        {error && <ErrorBanner message={error} onRetry={() => void loadNotes()} />}

        {showCreate ? (
          <form onSubmit={handleCreate} className="flex flex-col gap-3 flex-1">
            <div className="flex items-center justify-between">
              <h2 className="text-heading" style={{ color: 'var(--text-primary)' }}>
                New Note
              </h2>
              <button
                type="button"
                onClick={() => setShowCreate(false)}
                style={{ background: 'transparent', border: 'none', color: 'var(--text-muted)', cursor: 'pointer' }}
              >
                <X size={16} />
              </button>
            </div>
            <input
              type="text"
              value={newTitle}
              onChange={(e) => setNewTitle(e.target.value)}
              placeholder="Note title..."
              className="px-3 py-2 rounded-lg text-sm"
              style={{
                background: 'var(--bg-hover)',
                border: '1px solid var(--border-default)',
                color: 'var(--text-primary)',
              }}
              required
            />
            <textarea
              value={newContent}
              onChange={(e) => setNewContent(e.target.value)}
              placeholder="Write markdown content..."
              className="flex-1 px-3 py-2 rounded-lg text-xs resize-none"
              style={{
                background: 'var(--bg-hover)',
                border: '1px solid var(--border-default)',
                color: 'var(--text-primary)',
                fontFamily: 'var(--font-mono)',
              }}
            />
            <div className="flex justify-end">
              <button
                type="submit"
                disabled={creating}
                className="px-4 py-2 rounded-lg text-xs font-medium"
                style={{ background: 'var(--accent-indigo)', color: '#fff', border: 'none', cursor: 'pointer' }}
              >
                {creating ? 'Saving...' : 'Save Note'}
              </button>
            </div>
          </form>
        ) : selectedNote ? (
          <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }}>
            <h1 className="text-display mb-4" style={{ color: 'var(--text-primary)' }}>
              {selectedNote.title}
            </h1>
            <div
              className="prose prose-invert prose-sm max-w-none text-sm leading-relaxed whitespace-pre-wrap"
              style={{ color: 'var(--text-secondary)', fontFamily: 'var(--font-sans)' }}
            >
              {selectedNote.content}
            </div>
          </motion.div>
        ) : (
          <EmptyState
            title="Select a note"
            description="Choose a note from the list or create a new one."
            icon={<FileText size={18} />}
          />
        )}
      </div>
    </div>
  )
}
