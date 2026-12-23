'use client'

import dynamic from 'next/dynamic'
import { useCallback, useEffect, useState } from 'react'
import { Check, Code2, FileText, FolderKanban, FolderTree, Plus, RefreshCw, Save } from 'lucide-react'
import { api, isApiError } from '@/services/api'
import { EmptyState, ErrorBanner, LoadingState } from '@/components/ui/async-state'
import type { Note, Project } from '@/types'

const MonacoEditor = dynamic(
  () => import('@monaco-editor/react').then((m) => m.default),
  { ssr: false, loading: () => <div className="flex-1 shimmer" /> }
)

export default function EditorPage() {
  const [notes, setNotes] = useState<Note[]>([])
  const [projects, setProjects] = useState<Project[]>([])
  const [activeNoteId, setActiveNoteId] = useState<string | null>(null)
  const [draftContent, setDraftContent] = useState('')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [savedNotice, setSavedNotice] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const loadWorkspace = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [notesList, projectsList] = await Promise.all([
        api.notes.list(),
        api.projects.list(),
      ])
      setNotes(notesList)
      setProjects(projectsList)
      if (!activeNoteId && notesList.length > 0) {
        setActiveNoteId(notesList[0].id)
        setDraftContent(notesList[0].content)
      }
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to load workspace documents')
    } finally {
      setLoading(false)
    }
  }, [activeNoteId])

  useEffect(() => {
    void loadWorkspace()
  }, [loadWorkspace])

  const activeNote = notes.find((n) => n.id === activeNoteId) || null

  const handleSelectNote = (note: Note) => {
    setActiveNoteId(note.id)
    setDraftContent(note.content)
    setSavedNotice(false)
  }

  const handleCreateDocument = async () => {
    setError(null)
    try {
      const created = await api.notes.create({
        title: `scratch-${notes.length + 1}.md`,
        content: '# New Document\n',
      })
      setNotes((prev) => [created, ...prev])
      setActiveNoteId(created.id)
      setDraftContent(created.content)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to create document')
    }
  }

  const handleSave = async () => {
    if (!activeNote || saving) return
    setSaving(true)
    setError(null)
    setSavedNotice(false)
    try {
      const updated = await api.notes.update(activeNote.id, { content: draftContent })
      setNotes((prev) => prev.map((n) => (n.id === updated.id ? updated : n)))
      setSavedNotice(true)
      setTimeout(() => setSavedNotice(false), 2000)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to save document')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="h-full flex gap-0.5">
      {/* Workspace Explorer */}
      <div
        className="w-60 glass-panel p-2.5 flex flex-col overflow-y-auto"
        style={{ borderRadius: 'var(--radius-lg) 0 0 var(--radius-lg)' }}
      >
        <div
          className="flex items-center justify-between px-2 py-1.5 mb-2"
          style={{ borderBottom: '1px solid var(--border-subtle)' }}
        >
          <div className="flex items-center gap-2">
            <FolderTree size={14} style={{ color: 'var(--text-muted)' }} />
            <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
              Workspace
            </span>
          </div>
          <div className="flex items-center gap-1">
            <button
              onClick={() => void handleCreateDocument()}
              className="p-1 rounded hover:bg-white/5"
              style={{ background: 'transparent', border: 'none', color: 'var(--text-muted)', cursor: 'pointer' }}
              title="New Document"
            >
              <Plus size={12} />
            </button>
            <button
              onClick={() => void loadWorkspace()}
              className="p-1 rounded hover:bg-white/5"
              style={{ background: 'transparent', border: 'none', color: 'var(--text-muted)', cursor: 'pointer' }}
              title="Refresh"
            >
              <RefreshCw size={12} />
            </button>
          </div>
        </div>

        {loading ? (
          <LoadingState label="Loading files..." />
        ) : (
          <div className="space-y-3 text-xs">
            <div>
              <p
                className="px-2 py-1 text-[10px] uppercase tracking-wider"
                style={{ color: 'var(--text-ghost)', fontFamily: 'var(--font-mono)' }}
              >
                Documents ({notes.length})
              </p>
              {notes.length === 0 ? (
                <p className="px-2 py-1.5 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                  No documents yet
                </p>
              ) : (
                notes.map((note) => (
                  <button
                    key={note.id}
                    onClick={() => handleSelectNote(note)}
                    className="w-full flex items-center gap-2 px-2 py-1.5 rounded text-left transition-colors"
                    style={{
                      background: activeNote?.id === note.id ? 'var(--bg-active)' : 'transparent',
                      color: activeNote?.id === note.id ? 'var(--text-primary)' : 'var(--text-secondary)',
                      border: 'none',
                      cursor: 'pointer',
                    }}
                  >
                    <FileText size={12} style={{ color: 'var(--accent-indigo-light)', flexShrink: 0 }} />
                    <span className="truncate">{note.title}</span>
                  </button>
                ))
              )}
            </div>

            <div>
              <p
                className="px-2 py-1 text-[10px] uppercase tracking-wider"
                style={{ color: 'var(--text-ghost)', fontFamily: 'var(--font-mono)' }}
              >
                Projects ({projects.length})
              </p>
              {projects.length === 0 ? (
                <p className="px-2 py-1.5 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                  No projects yet
                </p>
              ) : (
                projects.map((proj) => (
                  <div
                    key={proj.id}
                    className="flex items-center gap-2 px-2 py-1.5 rounded"
                    style={{ color: 'var(--text-secondary)' }}
                  >
                    <FolderKanban size={12} style={{ color: 'var(--accent-cyan)', flexShrink: 0 }} />
                    <span className="truncate">{proj.name}</span>
                  </div>
                ))
              )}
            </div>
          </div>
        )}
      </div>

      {/* Monaco Editor */}
      <div
        className="flex-1 glass-panel overflow-hidden flex flex-col"
        style={{ borderRadius: '0 var(--radius-lg) var(--radius-lg) 0' }}
      >
        {error && (
          <div className="p-2">
            <ErrorBanner message={error} onRetry={() => void loadWorkspace()} />
          </div>
        )}

        <div
          className="flex items-center justify-between px-3 h-10"
          style={{ borderBottom: '1px solid var(--border-subtle)' }}
        >
          <div className="flex items-center gap-2 text-xs" style={{ color: 'var(--text-primary)' }}>
            <Code2 size={12} style={{ color: 'var(--accent-indigo)' }} />
            <span>{activeNote ? activeNote.title : 'No document selected'}</span>
          </div>

          {activeNote && (
            <div className="flex items-center gap-2">
              {savedNotice && (
                <span className="flex items-center gap-1 text-[11px]" style={{ color: 'var(--accent-emerald)' }}>
                  <Check size={12} /> Saved
                </span>
              )}
              <button
                onClick={() => void handleSave()}
                disabled={saving}
                className="flex items-center gap-1.5 px-2.5 py-1 rounded text-xs font-medium"
                style={{
                  background: 'var(--accent-indigo)',
                  color: '#fff',
                  border: 'none',
                  cursor: saving ? 'wait' : 'pointer',
                }}
              >
                <Save size={12} />
                {saving ? 'Saving...' : 'Save'}
              </button>
            </div>
          )}
        </div>

        <div className="flex-1 min-h-0">
          {loading ? (
            <LoadingState label="Initializing editor..." />
          ) : !activeNote ? (
            <EmptyState
              title="No workspace document open"
              description="Create a new document from the workspace sidebar to edit with Monaco."
              icon={<Code2 size={18} />}
              action={
                <button
                  onClick={() => void handleCreateDocument()}
                  className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium"
                  style={{
                    background: 'var(--accent-indigo)',
                    color: '#fff',
                    border: 'none',
                    cursor: 'pointer',
                  }}
                >
                  <Plus size={12} /> New Document
                </button>
              }
            />
          ) : (
            <MonacoEditor
              height="100%"
              path={activeNote.id}
              defaultLanguage="markdown"
              value={draftContent}
              onChange={(val) => setDraftContent(val ?? '')}
              theme="vs-dark"
              options={{
                minimap: { enabled: true, scale: 1 },
                fontSize: 13,
                fontFamily: "'JetBrains Mono', 'Fira Code', monospace",
                fontLigatures: true,
                lineHeight: 22,
                padding: { top: 12 },
                scrollbar: { verticalScrollbarSize: 6, horizontalScrollbarSize: 6 },
                renderLineHighlight: 'gutter',
                cursorBlinking: 'smooth',
                smoothScrolling: true,
                bracketPairColorization: { enabled: true },
                guides: { bracketPairs: true },
              }}
            />
          )}
        </div>
      </div>
    </div>
  )
}
