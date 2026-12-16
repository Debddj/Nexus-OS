'use client'

import { motion } from 'framer-motion'
import { Workflow, Plus, Play, Pause, Clock, Zap, Webhook, Calendar, Github, Mail } from 'lucide-react'

const sampleAutomations = [
  { id: '1', name: 'Daily Code Review', trigger: 'cron', schedule: 'Every day at 9:00 AM', isEnabled: true, runCount: 14, lastRun: '2h ago' },
  { id: '2', name: 'GitHub PR Auto-Review', trigger: 'webhook', schedule: 'On PR created', isEnabled: true, runCount: 47, lastRun: '30m ago' },
  { id: '3', name: 'Research Digest', trigger: 'cron', schedule: 'Every Monday at 8:00 AM', isEnabled: false, runCount: 6, lastRun: '5d ago' },
  { id: '4', name: 'Memory Consolidation', trigger: 'cron', schedule: 'Every 6 hours', isEnabled: true, runCount: 120, lastRun: '1h ago' },
]

const triggerIcons: Record<string, typeof Clock> = {
  cron: Clock, webhook: Webhook, event: Zap, manual: Play, github: Github, email: Mail, calendar: Calendar,
}

export default function AutomationsPage() {
  return (
    <div className="h-full flex flex-col gap-3">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-heading" style={{ color: 'var(--text-primary)' }}>Automations</h1>
          <p className="text-caption mt-0.5">Visual workflow builder & automation engine</p>
        </div>
        <button className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium"
                style={{ background: 'var(--accent-indigo)', color: '#fff', border: 'none', cursor: 'pointer' }}>
          <Plus size={12} /> New Workflow
        </button>
      </div>

      <div className="grid grid-cols-2 gap-3">
        {sampleAutomations.map((auto, i) => {
          const TriggerIcon = triggerIcons[auto.trigger] || Zap
          return (
            <motion.div
              key={auto.id}
              className="glass-panel p-4 cursor-pointer"
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: i * 0.05 }}
              whileHover={{ borderColor: 'var(--border-strong)' }}
            >
              <div className="flex items-start justify-between mb-3">
                <div className="flex items-center gap-3">
                  <div className="w-9 h-9 rounded-xl flex items-center justify-center"
                       style={{ background: auto.isEnabled ? 'var(--accent-indigo-glow)' : 'var(--bg-hover)',
                                border: `1px solid ${auto.isEnabled ? 'rgba(99,102,241,0.2)' : 'var(--border-default)'}` }}>
                    <Workflow size={16} style={{ color: auto.isEnabled ? 'var(--accent-indigo)' : 'var(--text-ghost)' }} />
                  </div>
                  <div>
                    <p className="text-sm font-medium" style={{ color: 'var(--text-primary)' }}>{auto.name}</p>
                    <div className="flex items-center gap-1.5 mt-0.5">
                      <TriggerIcon size={10} style={{ color: 'var(--text-ghost)' }} />
                      <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>{auto.schedule}</span>
                    </div>
                  </div>
                </div>
                <div className={`status-dot ${auto.isEnabled ? 'online' : 'offline'}`} />
              </div>

              <div className="flex items-center gap-4">
                <span className="text-[10px]" style={{ color: 'var(--text-ghost)', fontFamily: 'var(--font-mono)' }}>
                  {auto.runCount} runs
                </span>
                <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                  Last: {auto.lastRun}
                </span>
              </div>
            </motion.div>
          )
        })}
      </div>

      {/* Workflow builder placeholder */}
      <div className="flex-1 glass-panel flex items-center justify-center">
        <div className="flex flex-col items-center gap-3">
          <Workflow size={32} style={{ color: 'var(--text-ghost)' }} />
          <p className="text-sm" style={{ color: 'var(--text-muted)' }}>
            Select a workflow to edit, or create a new one
          </p>
          <p className="text-xs" style={{ color: 'var(--text-ghost)' }}>
            Drag-and-drop visual builder coming in Phase 3
          </p>
        </div>
      </div>
    </div>
  )
}
