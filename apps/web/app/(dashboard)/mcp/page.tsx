'use client'

import { motion } from 'framer-motion'
import { Plug, CheckCircle2, XCircle, AlertCircle, Settings2, RefreshCw, Wrench } from 'lucide-react'
import { getStatusColor } from '@/lib/utils'

const sampleServers = [
  { id: 'filesystem', name: 'Filesystem', description: 'Read/write files and directories', transport: 'stdio', tools: 5, status: 'healthy' },
  { id: 'github', name: 'GitHub', description: 'Repository management, PRs, issues', transport: 'stdio', tools: 12, status: 'unknown' },
  { id: 'postgres', name: 'PostgreSQL', description: 'Database queries and management', transport: 'stdio', tools: 4, status: 'unknown' },
  { id: 'web-search', name: 'Web Search', description: 'Internet search and browsing', transport: 'sse', tools: 3, status: 'unknown' },
  { id: 'docker', name: 'Docker', description: 'Container management', transport: 'stdio', tools: 8, status: 'unknown' },
]

export default function MCPPage() {
  return (
    <div className="h-full flex flex-col gap-3">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-heading" style={{ color: 'var(--text-primary)' }}>MCP Ecosystem</h1>
          <p className="text-caption mt-0.5">Model Context Protocol servers & tools</p>
        </div>
        <div className="flex items-center gap-2">
          <button className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs"
                  style={{ background: 'var(--bg-hover)', border: '1px solid var(--border-default)', color: 'var(--text-secondary)', cursor: 'pointer' }}>
            <RefreshCw size={12} /> Discover
          </button>
          <button className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium"
                  style={{ background: 'var(--accent-indigo)', color: '#fff', border: 'none', cursor: 'pointer' }}>
            <Plug size={12} /> Add Server
          </button>
        </div>
      </div>

      <div className="grid grid-cols-3 gap-3">
        {sampleServers.map((server, i) => (
          <motion.div
            key={server.id}
            className="glass-panel p-4"
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: i * 0.05 }}
          >
            <div className="flex items-center justify-between mb-3">
              <div className="flex items-center gap-2">
                <Plug size={16} style={{ color: 'var(--accent-cyan)' }} />
                <span className="text-sm font-medium" style={{ color: 'var(--text-primary)' }}>
                  {server.name}
                </span>
              </div>
              <div className="w-2 h-2 rounded-full" style={{ background: getStatusColor(server.status) }} />
            </div>
            <p className="text-xs mb-3" style={{ color: 'var(--text-muted)' }}>{server.description}</p>
            <div className="flex items-center gap-3 text-[10px]" style={{ color: 'var(--text-ghost)', fontFamily: 'var(--font-mono)' }}>
              <span>{server.transport.toUpperCase()}</span>
              <span>·</span>
              <span className="flex items-center gap-1"><Wrench size={9} /> {server.tools} tools</span>
            </div>
          </motion.div>
        ))}
      </div>
    </div>
  )
}
