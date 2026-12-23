'use client'

import { useCallback, useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import {
  BarChart3,
  Brain,
  Bug,
  Code2,
  Database,
  FileText,
  GitBranch,
  Globe,
  Play,
  RefreshCw,
  Search,
  Shield,
  Terminal,
  Users,
} from 'lucide-react'
import { useAgentStore } from '@/stores'
import { api, isApiError } from '@/services/api'
import { EmptyState, ErrorBanner, LoadingState } from '@/components/ui/async-state'
import { OrchestrationPanel } from '@/components/orchestration/orchestration-panel'
import { formatRelativeTime, getStatusColor } from '@/lib/utils'
import type { AgentExecution, AgentStatus } from '@/types'

const agentIcons: Record<
  string,
  React.ComponentType<{ size?: number; style?: React.CSSProperties; className?: string }>
> = {
  ceo: Brain,
  planner: BarChart3,
  researcher: Search,
  coder: Code2,
  debugger: Bug,
  reviewer: FileText,
  docs: FileText,
  tester: Shield,
  devops: GitBranch,
  architect: Globe,
  'data-sci': BarChart3,
  security: Shield,
  'terminal-agent': Terminal,
  'git-agent': GitBranch,
  'browser-agent': Globe,
  'memory-agent': Database,
}

const statusLabels: Record<AgentStatus, string> = {
  idle: 'Idle',
  running: 'Running',
  thinking: 'Thinking',
  executing: 'Executing',
  waiting: 'Waiting',
  error: 'Error',
}

export default function AgentsPage() {
  const { agents, setAgents, updateAgentStatus } = useAgentStore()
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [executions, setExecutions] = useState<AgentExecution[]>([])
  const [taskInput, setTaskInput] = useState('')
  const [loading, setLoading] = useState(true)
  const [executing, setExecuting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const loadAgents = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const list = await api.agents.list()
      setAgents(list)
      if (!selectedId && list.length > 0) {
        setSelectedId(list[0].id)
      }
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to load agents')
    } finally {
      setLoading(false)
    }
  }, [selectedId, setAgents])

  useEffect(() => {
    void loadAgents()
  }, [loadAgents])

  useEffect(() => {
    if (!selectedId) {
      setExecutions([])
      return
    }
    let cancelled = false
    api.agents
      .getExecutions(selectedId)
      .then((list) => {
        if (!cancelled) setExecutions(list)
      })
      .catch(() => {
        if (!cancelled) setExecutions([])
      })
    return () => {
      cancelled = true
    }
  }, [selectedId])

  const selectedAgent = agents.find((a) => a.id === selectedId)
  const activeCount = agents.filter((a) => a.status !== 'idle').length

  const handleExecute = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!selectedAgent || executing) return

    const prompt = taskInput.trim() || `Run default check on ${selectedAgent.name}`
    setExecuting(true)
    setError(null)
    updateAgentStatus(selectedAgent.id, 'executing', prompt)

    try {
      const execution = await api.agents.execute(selectedAgent.id, { prompt })
      setExecutions((prev) => [execution, ...prev])
      setTaskInput('')
      const updatedList = await api.agents.list()
      setAgents(updatedList)
    } catch (err) {
      updateAgentStatus(selectedAgent.id, 'error')
      setError(isApiError(err) ? err.detail : 'Agent execution failed')
    } finally {
      setExecuting(false)
    }
  }

  return (
    <div className="h-full flex gap-3">
      {/* ── Agent Grid ────────────────────────────────────── */}
      <div className="flex-1 flex flex-col gap-3 overflow-y-auto">
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-heading" style={{ color: 'var(--text-primary)' }}>
              Agent Pool
            </h1>
            <p className="text-caption mt-0.5">
              {activeCount} active · {agents.length} total
            </p>
          </div>
          <button
            onClick={() => void loadAgents()}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium"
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

        {error && <ErrorBanner message={error} onRetry={() => void loadAgents()} />}

        {loading ? (
          <LoadingState label="Loading agent pool..." />
        ) : agents.length === 0 ? (
          <EmptyState
            title="No agents registered"
            description="Agents from the backend database will appear here."
            icon={<Users size={18} />}
          />
        ) : (
          <motion.div
            className="grid grid-cols-4 gap-2"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
          >
            {agents.map((agent, i) => {
              const Icon = agentIcons[agent.slug || agent.id] || Users
              const isActive = agent.status !== 'idle'

              return (
                <motion.div
                  key={agent.id}
                  initial={{ opacity: 0, y: 10 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: i * 0.02 }}
                  onClick={() => setSelectedId(agent.id)}
                  className="glass-panel p-3 cursor-pointer transition-all group"
                  style={{
                    borderColor: selectedId === agent.id ? 'var(--border-active)' : 'var(--border-default)',
                  }}
                >
                  <div className="flex items-center justify-between mb-2">
                    <div
                      className="w-8 h-8 rounded-lg flex items-center justify-center"
                      style={{
                        background: isActive ? 'var(--accent-cyan-glow)' : 'var(--bg-hover)',
                        border: `1px solid ${isActive ? 'rgba(34,211,238,0.2)' : 'var(--border-default)'}`,
                      }}
                    >
                      <Icon
                        size={16}
                        style={{
                          color: isActive ? 'var(--accent-cyan)' : 'var(--text-muted)',
                        }}
                      />
                    </div>
                    <div
                      className="w-2 h-2 rounded-full"
                      style={{ background: getStatusColor(agent.status) }}
                    />
                  </div>

                  <p className="text-xs font-medium mb-0.5 truncate" style={{ color: 'var(--text-primary)' }}>
                    {agent.name}
                  </p>
                  <p className="text-[10px] line-clamp-1" style={{ color: 'var(--text-ghost)' }}>
                    {agent.description}
                  </p>

                  {agent.currentTask && (
                    <div
                      className="mt-2 px-2 py-1 rounded text-[10px] truncate"
                      style={{
                        background: 'var(--accent-indigo-glow)',
                        color: 'var(--accent-indigo-light)',
                      }}
                    >
                      {agent.currentTask}
                    </div>
                  )}
                </motion.div>
              )
            })}
          </motion.div>
        )}

        <div className="mt-4">
          <OrchestrationPanel />
        </div>
      </div>

      {/* ── Agent Detail Panel ────────────────────────────── */}
      {selectedAgent && (
        <motion.div
          className="w-80 glass-panel p-4 overflow-y-auto flex flex-col gap-4"
          initial={{ opacity: 0, x: 20 }}
          animate={{ opacity: 1, x: 0 }}
        >
          <div className="flex items-center gap-3">
            <div
              className="w-10 h-10 rounded-xl flex items-center justify-center"
              style={{
                background: 'var(--accent-indigo-glow)',
                border: '1px solid rgba(99,102,241,0.2)',
              }}
            >
              {(() => {
                const Icon = agentIcons[selectedAgent.slug || selectedAgent.id] || Users
                return <Icon size={20} style={{ color: 'var(--accent-indigo-light)' }} />
              })()}
            </div>
            <div className="min-w-0">
              <h3 className="text-subheading truncate" style={{ color: 'var(--text-primary)' }}>
                {selectedAgent.name}
              </h3>
              <p className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                {statusLabels[selectedAgent.status]} · {selectedAgent.defaultModelId}
              </p>
            </div>
          </div>

          <p className="text-xs" style={{ color: 'var(--text-secondary)' }}>
            {selectedAgent.description}
          </p>

          <div className="p-2.5 rounded-lg" style={{ background: 'var(--bg-hover)' }}>
            <p className="text-[10px] uppercase tracking-wider mb-1" style={{ color: 'var(--text-ghost)' }}>
              Executions
            </p>
            <p className="text-sm font-semibold tabular-nums" style={{ color: 'var(--text-primary)' }}>
              {selectedAgent.executionCount}
            </p>
          </div>

          <form onSubmit={handleExecute} className="space-y-2">
            <input
              type="text"
              value={taskInput}
              onChange={(e) => setTaskInput(e.target.value)}
              placeholder="Describe task for agent..."
              className="w-full px-3 py-2 rounded-lg text-xs outline-none"
              style={{
                background: 'var(--bg-hover)',
                border: '1px solid var(--border-default)',
                color: 'var(--text-primary)',
              }}
            />
            <button
              type="submit"
              disabled={executing}
              className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-lg text-xs font-medium transition-colors"
              style={{
                background: 'var(--accent-indigo)',
                color: '#fff',
                border: 'none',
                cursor: executing ? 'wait' : 'pointer',
              }}
            >
              <Play size={12} />
              {executing ? 'Dispatching...' : 'Execute Task'}
            </button>
          </form>

          {/* Execution history */}
          <div>
            <p className="text-[10px] uppercase tracking-wider mb-2" style={{ color: 'var(--text-ghost)' }}>
              Recent Runs
            </p>
            {executions.length === 0 ? (
              <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
                No executions recorded yet.
              </p>
            ) : (
              <div className="space-y-1.5">
                {executions.slice(0, 6).map((exec) => (
                  <div
                    key={exec.id}
                    className="p-2 rounded-lg text-xs"
                    style={{ background: 'var(--bg-hover)' }}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-medium" style={{ color: 'var(--text-primary)' }}>
                        {exec.taskDescription || 'Execution'}
                      </span>
                      <span
                        className="text-[10px] uppercase"
                        style={{ color: getStatusColor(exec.status), fontFamily: 'var(--font-mono)' }}
                      >
                        {exec.status}
                      </span>
                    </div>
                    <p className="text-[10px] mt-0.5" style={{ color: 'var(--text-ghost)' }}>
                      {formatRelativeTime(exec.createdAt)}
                    </p>
                  </div>
                ))}
              </div>
            )}
          </div>
        </motion.div>
      )}
    </div>
  )
}
