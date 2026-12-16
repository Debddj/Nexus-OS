'use client'

import { useState } from 'react'
import { motion } from 'framer-motion'
import { FileText, Plus, Search, Pin, Tag, Clock } from 'lucide-react'
import { formatRelativeTime, cn } from '@/lib/utils'

const sampleNotes = [
  { id: '1', title: 'Nexus OS Architecture Decisions', content: '# Architecture\n\n## Decision: Monorepo with Turborepo\n\nWe chose a monorepo structure to share types between frontend and backend...', tags: ['architecture', 'nexus-os'], isPinned: true, updatedAt: new Date(Date.now() - 1800000).toISOString() },
  { id: '2', title: 'LangGraph Agent Patterns', content: '# Agent Patterns\n\n## Supervisor-Worker\n\nThe supervisor agent delegates tasks to specialized workers...', tags: ['ai', 'agents'], isPinned: false, updatedAt: new Date(Date.now() - 7200000).toISOString() },
  { id: '3', title: 'Memory Architecture Notes', content: '# Memory Types\n\n1. Semantic — vector embeddings in Qdrant\n2. Episodic — timestamped events\n3. Procedural — learned patterns...', tags: ['memory', 'architecture'], isPinned: false, updatedAt: new Date(Date.now() - 86400000).toISOString() },
]

export default function NotesPage() {
  const [selectedId, setSelectedId] = useState(sampleNotes[0].id)
  const selectedNote = sampleNotes.find((n) => n.id === selectedId)

  return (
    <div className="h-full flex gap-0.5">
      {/* Note list */}
      <div className="w-72 glass-panel p-3 flex flex-col overflow-hidden"
           style={{ borderRadius: 'var(--radius-lg) 0 0 var(--radius-lg)' }}>
        <div className="flex items-center justify-between mb-3">
          <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>Notes</span>
          <button style={{ background: 'transparent', border: 'none', cursor: 'pointer', color: 'var(--text-muted)' }}>
            <Plus size={14} />
          </button>
        </div>

        <div className="flex items-center gap-2 px-2 py-1.5 rounded-lg mb-3"
             style={{ background: 'var(--bg-hover)', border: '1px solid var(--border-default)' }}>
          <Search size={12} style={{ color: 'var(--text-ghost)' }} />
          <input type="text" placeholder="Search notes..." className="bg-transparent border-none outline-none text-xs flex-1"
                 style={{ color: 'var(--text-primary)' }} />
        </div>

        <div className="flex-1 overflow-y-auto flex flex-col gap-1">
          {sampleNotes.map((note) => (
            <button
              key={note.id}
              onClick={() => setSelectedId(note.id)}
              className="text-left p-3 rounded-lg transition-colors"
              style={{
                background: selectedId === note.id ? 'var(--bg-active)' : 'transparent',
                border: 'none', cursor: 'pointer',
              }}
            >
              <div className="flex items-center gap-1 mb-1">
                {note.isPinned && <Pin size={10} style={{ color: 'var(--accent-amber)' }} />}
                <p className="text-xs font-medium truncate" style={{ color: 'var(--text-primary)' }}>
                  {note.title}
                </p>
              </div>
              <div className="flex items-center gap-2">
                <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                  {formatRelativeTime(note.updatedAt)}
                </span>
                {note.tags.map((tag) => (
                  <span key={tag} className="text-[9px] px-1 rounded"
                        style={{ background: 'var(--bg-hover)', color: 'var(--text-ghost)' }}>
                    {tag}
                  </span>
                ))}
              </div>
            </button>
          ))}
        </div>
      </div>

      {/* Editor */}
      <div className="flex-1 glass-panel p-6 overflow-y-auto"
           style={{ borderRadius: '0 var(--radius-lg) var(--radius-lg) 0' }}>
        {selectedNote && (
          <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }}>
            <h1 className="text-display mb-4" style={{ color: 'var(--text-primary)' }}>
              {selectedNote.title}
            </h1>
            <div className="prose prose-invert prose-sm max-w-none text-sm leading-relaxed"
                 style={{ color: 'var(--text-secondary)', fontFamily: 'var(--font-sans)' }}>
              {selectedNote.content.split('\n').map((line, i) => {
                if (line.startsWith('# ')) return <h1 key={i} style={{ color: 'var(--text-primary)' }}>{line.slice(2)}</h1>
                if (line.startsWith('## ')) return <h2 key={i} style={{ color: 'var(--text-primary)', fontSize: '1.1rem' }}>{line.slice(3)}</h2>
                if (line.startsWith('1. ') || line.startsWith('2. ') || line.startsWith('3. ')) return <p key={i}>{line}</p>
                return <p key={i}>{line}</p>
              })}
            </div>
          </motion.div>
        )}
      </div>
    </div>
  )
}
