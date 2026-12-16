'use client'

import { useAppStore } from '@/stores'
import { formatCompact, formatCost } from '@/lib/utils'
import { Activity, Zap, DollarSign, Clock } from 'lucide-react'

export function BottomBar() {
  const { metrics } = useAppStore()

  return (
    <footer
      className="nexus-bottombar flex items-center justify-between px-4 glass"
      style={{
        borderTop: '1px solid var(--border-subtle)',
        fontSize: '11px',
        fontFamily: 'var(--font-mono)',
        color: 'var(--text-muted)',
        zIndex: 40,
      }}
    >
      {/* Left: System status */}
      <div className="flex items-center gap-4">
        <span className="flex items-center gap-1">
          <Activity size={11} style={{ color: 'var(--accent-emerald)' }} />
          CPU {metrics?.cpuPercent ?? 0}%
        </span>
        <span className="flex items-center gap-1">
          <Zap size={11} style={{ color: 'var(--accent-amber)' }} />
          RAM {metrics?.memoryPercent ?? 0}%
        </span>
        {metrics?.gpuPercent !== undefined && (
          <span className="flex items-center gap-1">
            GPU {metrics.gpuPercent}%
          </span>
        )}
      </div>

      {/* Center: Active agents */}
      <div className="flex items-center gap-3">
        <span>
          Agents: <span style={{ color: 'var(--text-secondary)' }}>
            {metrics?.activeAgents ?? 0} active
          </span>
        </span>
        <span style={{ color: 'var(--border-default)' }}>│</span>
        <span>
          Tokens: <span style={{ color: 'var(--text-secondary)' }}>
            {formatCompact(metrics?.totalTokensToday ?? 0)}
          </span>
        </span>
      </div>

      {/* Right: Cost & latency */}
      <div className="flex items-center gap-4">
        <span className="flex items-center gap-1">
          <DollarSign size={11} />
          Today: {formatCost(metrics?.totalCostToday ?? 0)}
        </span>
        <span className="flex items-center gap-1">
          <Clock size={11} />
          Avg: {metrics?.avgLatencyMs ?? 0}ms
        </span>
      </div>
    </footer>
  )
}
