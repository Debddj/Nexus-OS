'use client'

import { useCallback, useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import { Calendar, Clock, Github, Mail, Play, RefreshCw, Webhook, Workflow, Zap } from 'lucide-react'
import { api, isApiError } from '@/services/api'
import { WorkflowEditor } from '@/components/automations/workflow-editor'
import { EmptyState, ErrorBanner, LoadingState } from '@/components/ui/async-state'
import { formatRelativeTime } from '@/lib/utils'
import type { Automation } from '@/types'

const triggerIcons: Record<string, typeof Clock> = {
  cron: Clock,
  webhook: Webhook,
  event: Zap,
  manual: Play,
  github: Github,
  email: Mail,
  calendar: Calendar,
}

export default function AutomationsPage() {
  const [automations, setAutomations] = useState<Automation[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const loadAutomations = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const list = await api.automations.list()
      setAutomations(list)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to load automations')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadAutomations()
  }, [loadAutomations])

  return (
    <div className="h-full flex flex-col gap-3">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-heading" style={{ color: 'var(--text-primary)' }}>
            Automations
          </h1>
          <p className="text-caption mt-0.5">Visual workflow builder & automation engine</p>
        </div>
        <button
          onClick={() => void loadAutomations()}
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

      {error && <ErrorBanner message={error} onRetry={() => void loadAutomations()} />}

      <WorkflowEditor />

      <div className="flex-1 overflow-y-auto">
        {loading ? (
          <LoadingState label="Loading automations..." />
        ) : automations.length === 0 ? (
          <div className="h-full glass-panel">
            <EmptyState
              title="No automations configured"
              description="Workflow triggers and scheduled automations from FastAPI will appear here."
              icon={<Workflow size={18} />}
            />
          </div>
        ) : (
          <div className="grid grid-cols-2 gap-3">
            {automations.map((auto, i) => {
              const TriggerIcon = triggerIcons[auto.triggerType] || Zap
              return (
                <motion.div
                  key={auto.id}
                  className="glass-panel p-4"
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: i * 0.04 }}
                >
                  <div className="flex items-start justify-between mb-3">
                    <div className="flex items-center gap-3">
                      <div
                        className="w-9 h-9 rounded-xl flex items-center justify-center"
                        style={{
                          background: auto.isEnabled ? 'var(--accent-indigo-glow)' : 'var(--bg-hover)',
                          border: `1px solid ${auto.isEnabled ? 'rgba(99,102,241,0.2)' : 'var(--border-default)'}`,
                        }}
                      >
                        <Workflow
                          size={16}
                          style={{ color: auto.isEnabled ? 'var(--accent-indigo)' : 'var(--text-ghost)' }}
                        />
                      </div>
                      <div>
                        <p className="text-sm font-medium" style={{ color: 'var(--text-primary)' }}>
                          {auto.name}
                        </p>
                        <div className="flex items-center gap-1.5 mt-0.5">
                          <TriggerIcon size={10} style={{ color: 'var(--text-ghost)' }} />
                          <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                            {auto.description || auto.triggerType}
                          </span>
                        </div>
                      </div>
                    </div>
                    <div className={`status-dot ${auto.isEnabled ? 'online' : 'offline'}`} />
                  </div>

                  <div className="flex items-center gap-4">
                    <span
                      className="text-[10px]"
                      style={{ color: 'var(--text-ghost)', fontFamily: 'var(--font-mono)' }}
                    >
                      {auto.runCount} runs
                    </span>
                    {auto.lastRunAt && (
                      <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                        Last: {formatRelativeTime(auto.lastRunAt)}
                      </span>
                    )}
                  </div>
                </motion.div>
              )
            })}
          </div>
        )}
      </div>
    </div>
  )
}
