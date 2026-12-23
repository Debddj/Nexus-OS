'use client'

import { useEffect, useState } from 'react'
import {
  Brain,
  Code2,
  Database,
  FileText,
  MessageSquare,
  Search as SearchIcon,
  Users,
} from 'lucide-react'
import { api, isApiError } from '@/services/api'
import { EmptyState, ErrorBanner, LoadingState } from '@/components/ui/async-state'

const resultTypes = [
  { id: 'all', label: 'All', icon: SearchIcon },
  { id: 'memory', label: 'Memory', icon: Database },
  { id: 'note', label: 'Notes', icon: FileText },
  { id: 'conversation', label: 'Conversations', icon: MessageSquare },
  { id: 'project', label: 'Projects', icon: Code2 },
  { id: 'task', label: 'Tasks', icon: Users },
]

export default function SearchPage() {
  const [query, setQuery] = useState('')
  const [activeFilter, setActiveFilter] = useState('all')
  const [results, setResults] = useState<Array<Record<string, unknown>>>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const q = query.trim()
    if (!q) {
      setResults([])
      setError(null)
      return
    }

    const timer = setTimeout(() => {
      setLoading(true)
      setError(null)
      api.search
        .query(q, activeFilter === 'all' ? undefined : activeFilter)
        .then((res) => setResults(res))
        .catch((err) => {
          setError(isApiError(err) ? err.detail : 'Search request failed')
        })
        .finally(() => setLoading(false))
    }, 250)

    return () => clearTimeout(timer)
  }, [query, activeFilter])

  return (
    <div className="h-full flex flex-col gap-4 max-w-3xl mx-auto">
      <div className="pt-8">
        <h1 className="text-display text-center mb-6" style={{ color: 'var(--text-primary)' }}>
          Search <span style={{ color: 'var(--accent-indigo)' }}>Everything</span>
        </h1>

        <div
          className="glass-panel p-1 flex items-center gap-2"
          style={{ borderColor: query ? 'var(--border-active)' : 'var(--border-default)' }}
        >
          <SearchIcon size={18} className="ml-3" style={{ color: 'var(--text-muted)' }} />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search across memory, notes, conversations, projects, agents..."
            className="flex-1 bg-transparent border-none outline-none text-sm py-3"
            style={{ color: 'var(--text-primary)' }}
            autoFocus
          />
          <kbd
            className="text-[10px] px-2 py-1 rounded mr-2"
            style={{
              background: 'var(--bg-active)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-ghost)',
              fontFamily: 'var(--font-mono)',
            }}
          >
            ⌘K
          </kbd>
        </div>
      </div>

      {/* Filters */}
      <div className="flex items-center gap-1 flex-wrap">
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

      {error && <ErrorBanner message={error} />}

      {/* Results */}
      <div className="flex-1 overflow-y-auto">
        {!query.trim() ? (
          <EmptyState
            title="Semantic & keyword search"
            description="Type a query above to search across your Nexus OS workspace."
            icon={<Brain size={20} />}
          />
        ) : loading ? (
          <LoadingState label="Searching Nexus OS..." />
        ) : results.length === 0 ? (
          <EmptyState
            title="No matching results"
            description={`No records matched "${query.trim()}".`}
            icon={<SearchIcon size={18} />}
          />
        ) : (
          <div className="space-y-2">
            {results.map((item, idx) => (
              <div key={String(item.id ?? idx)} className="glass-panel p-3.5">
                <div className="flex items-center justify-between gap-2 mb-1">
                  <span className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                    {String(item.title ?? item.name ?? item.content ?? 'Result')}
                  </span>
                  {typeof item.type === 'string' && (
                    <span
                      className="text-[10px] px-1.5 py-0.5 rounded uppercase"
                      style={{
                        background: 'var(--bg-hover)',
                        color: 'var(--text-muted)',
                        fontFamily: 'var(--font-mono)',
                      }}
                    >
                      {item.type}
                    </span>
                  )}
                </div>
                {typeof item.snippet === 'string' && (
                  <p className="text-xs" style={{ color: 'var(--text-secondary)' }}>
                    {item.snippet}
                  </p>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
