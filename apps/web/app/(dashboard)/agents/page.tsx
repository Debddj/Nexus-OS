'use client'

import { useState } from 'react'
import { motion } from 'framer-motion'
import { useAgentStore } from '@/stores'
import {
  Users, Brain, Code2, Search, FileText, Bug, Shield,
  GitBranch, BarChart3, Terminal, Globe, Database, Calendar,
  Mail, Play, Pause, Settings2, ChevronRight, Activity,
} from 'lucide-react'
import { cn, getStatusColor } from '@/lib/utils'
import type { AgentDefinition, AgentStatus } from '@/types'

const defaultAgents: Partial<AgentDefinition>[] = [
  { id: 'ceo', name: 'CEO Agent', description: 'High-level orchestrator and decision maker', status: 'idle', executionCount: 0 },
  { id: 'planner', name: 'Planner', description: 'Breaks complex tasks into subtasks', status: 'idle', executionCount: 0 },
  { id: 'researcher', name: 'Research Agent', description: 'Deep web and knowledge research', status: 'idle', executionCount: 0 },
  { id: 'coder', name: 'Coding Agent', description: 'Code generation and modification', status: 'idle', executionCount: 0 },
  { id: 'debugger', name: 'Debugger', description: 'Bug hunting and error analysis', status: 'idle', executionCount: 0 },
  { id: 'reviewer', name: 'Code Reviewer', description: 'Code quality and best practices', status: 'idle', executionCount: 0 },
  { id: 'docs', name: 'Documentation Agent', description: 'Technical documentation writer', status: 'idle', executionCount: 0 },
  { id: 'tester', name: 'Testing Agent', description: 'Test generation and execution', status: 'idle', executionCount: 0 },
  { id: 'devops', name: 'DevOps Agent', description: 'CI/CD and infrastructure', status: 'idle', executionCount: 0 },
  { id: 'architect', name: 'Architecture Agent', description: 'System design and patterns', status: 'idle', executionCount: 0 },
  { id: 'data-sci', name: 'Data Science Agent', description: 'Analytics and ML pipelines', status: 'idle', executionCount: 0 },
  { id: 'security', name: 'Security Auditor', description: 'Vulnerability scanning and audit', status: 'idle', executionCount: 0 },
  { id: 'terminal-agent', name: 'Terminal Agent', description: 'Command execution and automation', status: 'idle', executionCount: 0 },
  { id: 'git-agent', name: 'Git Agent', description: 'Version control operations', status: 'idle', executionCount: 0 },
  { id: 'browser-agent', name: 'Browser Agent', description: 'Web browsing and scraping', status: 'idle', executionCount: 0 },
  { id: 'memory-agent', name: 'Memory Agent', description: 'Knowledge management and recall', status: 'idle', executionCount: 0 },
]

const agentIcons: Record<string, React.ComponentType<{ size?: number; style?: React.CSSProperties; className?: string }>> = {
  ceo: Brain, planner: BarChart3, researcher: Search, coder: Code2,
  debugger: Bug, reviewer: FileText, docs: FileText, tester: Shield,
  devops: GitBranch, architect: Globe, 'data-sci': BarChart3,
  security: Shield, 'terminal-agent': Terminal, 'git-agent': GitBranch,
  'browser-agent': Globe, 'memory-agent': Database,
}

const statusLabels: Record<AgentStatus, string> = {
  idle: 'Idle',
  thinking: 'Thinking',
  executing: 'Executing',
  waiting: 'Waiting',
  error: 'Error',
}

export default function AgentsPage() {
  const { agents: storeAgents } = useAgentStore()
  const [selectedId, setSelectedId] = useState<string | null>(null)

  const agents = storeAgents.length > 0 ? storeAgents : (defaultAgents as AgentDefinition[])
  const selectedAgent = agents.find((a) => a.id === selectedId)
  const activeCount = agents.filter((a) => a.status !== 'idle').length

  return (
    <div className="h-full flex gap-3">
      {/* ── Agent Grid ────────────────────────────────────── */}
      <div className="flex-1 flex flex-col gap-3 overflow-y-auto">
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-heading" style={{ color: 'var(--text-primary)' }}>Agent Pool</h1>
            <p className="text-caption mt-0.5">
              {activeCount} active · {agents.length} total
            </p>
          </div>
        </div>

        <motion.div
          className="grid grid-cols-4 gap-2"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ staggerChildren: 0.03 }}
        >
          {agents.map((agent, i) => {
            const Icon = agentIcons[agent.id] || Users
            const isActive = agent.status !== 'idle'

            return (
              <motion.div
                key={agent.id}
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: i * 0.03 }}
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
                    <Icon size={16} style={{
                      color: isActive ? 'var(--accent-cyan)' : 'var(--text-muted)',
                    }} />
                  </div>
                  <div
                    className="w-2 h-2 rounded-full"
                    style={{ background: getStatusColor(agent.status) }}
                  />
                </div>

                <p className="text-xs font-medium mb-0.5" style={{ color: 'var(--text-primary)' }}>
                  {agent.name}
                </p>
                <p className="text-[10px] line-clamp-1" style={{ color: 'var(--text-ghost)' }}>
                  {agent.description}
                </p>

                {agent.currentTask && (
                  <div className="mt-2 px-2 py-1 rounded text-[10px] truncate"
                       style={{
                         background: 'var(--accent-indigo-glow)',
                         color: 'var(--accent-indigo-light)',
                       }}>
                    {agent.currentTask}
                  </div>
                )}
              </motion.div>
            )
          })}
        </motion.div>
      </div>

      {/* ── Agent Detail Panel ────────────────────────────── */}
      {selectedAgent && (
        <motion.div
          className="w-80 glass-panel p-4 overflow-y-auto"
          initial={{ opacity: 0, x: 20 }}
          animate={{ opacity: 1, x: 0 }}
        >
          <div className="flex items-center gap-3 mb-4">
            <div
              className="w-10 h-10 rounded-xl flex items-center justify-center"
              style={{
                background: 'var(--accent-indigo-glow)',
                border: '1px solid rgba(99,102,241,0.2)',
              }}
            >
              {(() => { const Icon = agentIcons[selectedAgent.id] || Users; return <Icon size={20} /> })()}
            </div>
            <div>
              <h3 className="text-subheading" style={{ color: 'var(--text-primary)' }}>
                {selectedAgent.name}
              </h3>
              <p className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                {statusLabels[selectedAgent.status]}
              </p>
            </div>
          </div>

          <p className="text-xs mb-4" style={{ color: 'var(--text-secondary)' }}>
            {selectedAgent.description}
          </p>

          <div className="space-y-3">
            <div className="p-2.5 rounded-lg" style={{ background: 'var(--bg-hover)' }}>
              <p className="text-[10px] uppercase tracking-wider mb-1" style={{ color: 'var(--text-ghost)' }}>
                Executions
              </p>
              <p className="text-sm font-semibold tabular-nums" style={{ color: 'var(--text-primary)' }}>
                {selectedAgent.executionCount}
              </p>
            </div>

            <button
              className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-lg text-xs font-medium transition-colors"
              style={{
                background: 'var(--accent-indigo)',
                color: '#fff',
                border: 'none',
                cursor: 'pointer',
              }}
            >
              <Play size={12} />
              Execute Task
            </button>
          </div>
        </motion.div>
      )}
    </div>
  )
}
