'use client'

import { useCallback, useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import { Plug, RefreshCw, Wrench } from 'lucide-react'
import { api, isApiError } from '@/services/api'
import { EmptyState, ErrorBanner, LoadingState } from '@/components/ui/async-state'
import { getStatusColor } from '@/lib/utils'
import type { MCPServer } from '@/types'

export default function MCPPage() {
  const [servers, setServers] = useState<MCPServer[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const loadServers = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const list = await api.mcp.listServers()
      setServers(list)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to load MCP servers')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadServers()
  }, [loadServers])

  return (
    <div className="h-full flex flex-col gap-3">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-heading" style={{ color: 'var(--text-primary)' }}>
            MCP Ecosystem
          </h1>
          <p className="text-caption mt-0.5">Model Context Protocol servers & tools</p>
        </div>
        <button
          onClick={() => void loadServers()}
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
      </div>

      {error && <ErrorBanner message={error} onRetry={() => void loadServers()} />}

      <div className="flex-1 overflow-y-auto">
        {loading ? (
          <LoadingState label="Loading MCP servers..." />
        ) : servers.length === 0 ? (
          <div className="h-full glass-panel">
            <EmptyState
              title="No MCP servers registered"
              description="Registered Model Context Protocol servers will appear here."
              icon={<Plug size={18} />}
            />
          </div>
        ) : (
          <div className="grid grid-cols-3 gap-3">
            {servers.map((server, i) => (
              <motion.div
                key={server.id}
                className="glass-panel p-4"
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: i * 0.04 }}
              >
                <div className="flex items-center justify-between mb-3">
                  <div className="flex items-center gap-2">
                    <Plug size={16} style={{ color: 'var(--accent-cyan)' }} />
                    <span className="text-sm font-medium" style={{ color: 'var(--text-primary)' }}>
                      {server.name}
                    </span>
                  </div>
                  <div
                    className="w-2 h-2 rounded-full"
                    style={{ background: getStatusColor(server.healthStatus) }}
                  />
                </div>
                <p className="text-xs mb-3" style={{ color: 'var(--text-muted)' }}>
                  {server.description || 'MCP server'}
                </p>
                <div
                  className="flex items-center gap-3 text-[10px]"
                  style={{ color: 'var(--text-ghost)', fontFamily: 'var(--font-mono)' }}
                >
                  <span>{server.transport.toUpperCase()}</span>
                  <span>·</span>
                  <span className="flex items-center gap-1">
                    <Wrench size={9} /> {server.tools.length} tools
                  </span>
                </div>
              </motion.div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
