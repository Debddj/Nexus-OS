'use client'

import { motion } from 'framer-motion'
import { BarChart3, Activity, Cpu, Zap, DollarSign, Clock, Database, Users, TrendingUp } from 'lucide-react'
import { useAppStore } from '@/stores'
import { formatCompact, formatCost } from '@/lib/utils'

const metricCards = [
  { label: 'CPU Usage', value: '23%', icon: Cpu, color: 'var(--accent-cyan)', trend: '+2%' },
  { label: 'Memory', value: '4.2 GB', icon: Activity, color: 'var(--accent-emerald)', trend: '-0.1 GB' },
  { label: 'Tokens Today', value: '142K', icon: Zap, color: 'var(--accent-amber)', trend: '+18K' },
  { label: 'Cost Today', value: '$2.47', icon: DollarSign, color: 'var(--accent-rose)', trend: '+$0.42' },
  { label: 'Avg Latency', value: '380ms', icon: Clock, color: 'var(--accent-indigo)', trend: '-20ms' },
  { label: 'Requests', value: '284', icon: TrendingUp, color: 'var(--accent-purple)', trend: '+34' },
  { label: 'Memories', value: '1,247', icon: Database, color: 'var(--accent-cyan)', trend: '+12' },
  { label: 'Active Agents', value: '3', icon: Users, color: 'var(--accent-emerald)', trend: '0' },
]

export default function DashboardsPage() {
  return (
    <div className="h-full flex flex-col gap-3 overflow-y-auto">
      <div>
        <h1 className="text-heading" style={{ color: 'var(--text-primary)' }}>System Dashboard</h1>
        <p className="text-caption mt-0.5">Real-time system metrics & analytics</p>
      </div>

      {/* Metric cards */}
      <div className="grid grid-cols-4 gap-3">
        {metricCards.map((metric, i) => {
          const Icon = metric.icon
          return (
            <motion.div
              key={metric.label}
              className="glass-panel p-4"
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: i * 0.04 }}
            >
              <div className="flex items-center justify-between mb-3">
                <div className="w-8 h-8 rounded-lg flex items-center justify-center"
                     style={{ background: `${metric.color}15`, border: `1px solid ${metric.color}20` }}>
                  <Icon size={16} style={{ color: metric.color }} />
                </div>
                <span className="text-[10px] font-medium px-1.5 py-0.5 rounded"
                      style={{
                        background: metric.trend.startsWith('+') ? 'var(--accent-emerald-glow)' : 'var(--bg-hover)',
                        color: metric.trend.startsWith('+') ? 'var(--accent-emerald)' : 'var(--text-ghost)',
                      }}>
                  {metric.trend}
                </span>
              </div>
              <p className="text-xl font-bold tabular-nums" style={{ color: 'var(--text-primary)', fontFamily: 'var(--font-mono)' }}>
                {metric.value}
              </p>
              <p className="text-[11px] mt-0.5" style={{ color: 'var(--text-muted)' }}>
                {metric.label}
              </p>
            </motion.div>
          )
        })}
      </div>

      {/* Chart placeholders */}
      <div className="grid grid-cols-2 gap-3 flex-1">
        <div className="glass-panel p-4 flex flex-col">
          <h3 className="text-xs font-medium mb-3" style={{ color: 'var(--text-secondary)' }}>
            Token Usage (24h)
          </h3>
          <div className="flex-1 flex items-center justify-center">
            <p className="text-xs" style={{ color: 'var(--text-ghost)' }}>
              Recharts visualization will render with live data from backend
            </p>
          </div>
        </div>
        <div className="glass-panel p-4 flex flex-col">
          <h3 className="text-xs font-medium mb-3" style={{ color: 'var(--text-secondary)' }}>
            Model Performance
          </h3>
          <div className="flex-1 flex items-center justify-center">
            <p className="text-xs" style={{ color: 'var(--text-ghost)' }}>
              Latency comparison chart across models
            </p>
          </div>
        </div>
        <div className="glass-panel p-4 flex flex-col">
          <h3 className="text-xs font-medium mb-3" style={{ color: 'var(--text-secondary)' }}>
            Agent Activity
          </h3>
          <div className="flex-1 flex items-center justify-center">
            <p className="text-xs" style={{ color: 'var(--text-ghost)' }}>
              Agent execution heatmap
            </p>
          </div>
        </div>
        <div className="glass-panel p-4 flex flex-col">
          <h3 className="text-xs font-medium mb-3" style={{ color: 'var(--text-secondary)' }}>
            Cost Breakdown
          </h3>
          <div className="flex-1 flex items-center justify-center">
            <p className="text-xs" style={{ color: 'var(--text-ghost)' }}>
              Daily cost by provider/model
            </p>
          </div>
        </div>
      </div>
    </div>
  )
}
