'use client'

import { useState } from 'react'
import { motion } from 'framer-motion'
import { Search as SearchIcon, FileText, MessageSquare, Database, Brain, Code2, Users, Filter } from 'lucide-react'

const resultTypes = [
  { id: 'all', label: 'All', icon: SearchIcon },
  { id: 'memory', label: 'Memory', icon: Database },
  { id: 'notes', label: 'Notes', icon: FileText },
  { id: 'chat', label: 'Conversations', icon: MessageSquare },
  { id: 'code', label: 'Code', icon: Code2 },
  { id: 'agents', label: 'Agents', icon: Users },
]

export default function SearchPage() {
  const [query, setQuery] = useState('')
  const [activeFilter, setActiveFilter] = useState('all')

  return (
    <div className="h-full flex flex-col gap-4 max-w-3xl mx-auto">
      {/* Search header */}
      <div className="pt-8">
        <h1 className="text-display text-center mb-6" style={{ color: 'var(--text-primary)' }}>
          Search <span style={{ color: 'var(--accent-indigo)' }}>Everything</span>
        </h1>

        <div className="glass-panel p-1 flex items-center gap-2"
             style={{ borderColor: query ? 'var(--border-active)' : 'var(--border-default)' }}>
          <SearchIcon size={18} className="ml-3" style={{ color: 'var(--text-muted)' }} />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search across memory, notes, conversations, code, agents..."
            className="flex-1 bg-transparent border-none outline-none text-sm py-3"
            style={{ color: 'var(--text-primary)' }}
            autoFocus
          />
          <kbd className="text-[10px] px-2 py-1 rounded mr-2"
               style={{ background: 'var(--bg-active)', border: '1px solid var(--border-default)', color: 'var(--text-ghost)', fontFamily: 'var(--font-mono)' }}>
            ⌘⇧F
          </kbd>
        </div>
      </div>

      {/* Filters */}
      <div className="flex items-center gap-1">
        {resultTypes.map((type) => {
          const Icon = type.icon
          return (
            <button
              key={type.id}
              onClick={() => setActiveFilter(type.id)}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs transition-colors"
              style={{
                background: activeFilter === type.id ? 'var(--bg-active)' : 'transparent',
                color: activeFilter === type.id ? 'var(--text-primary)' : 'var(--text-muted)',
                border: `1px solid ${activeFilter === type.id ? 'var(--border-active)' : 'transparent'}`,
                cursor: 'pointer',
              }}
            >
              <Icon size={12} />
              {type.label}
            </button>
          )
        })}
      </div>

      {/* Results placeholder */}
      <div className="flex-1 flex items-center justify-center">
        {!query ? (
          <div className="flex flex-col items-center gap-3">
            <Brain size={32} style={{ color: 'var(--text-ghost)' }} />
            <p className="text-sm" style={{ color: 'var(--text-muted)' }}>
              AI-powered semantic search across your entire knowledge base
            </p>
            <p className="text-xs" style={{ color: 'var(--text-ghost)' }}>
              Search uses vector embeddings for meaning-based retrieval
            </p>
          </div>
        ) : (
          <p className="text-sm" style={{ color: 'var(--text-muted)' }}>
            Backend search will connect when Docker services are running
          </p>
        )}
      </div>
    </div>
  )
}
