'use client'

import { useCallback, useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import {
  Activity,
  BarChart3,
  Clock,
  Cpu,
  Database,
  DollarSign,
  Plus,
  RefreshCw,
  ShieldAlert,
  TrendingUp,
  Users,
  Wallet,
  X,
  Zap,
} from 'lucide-react'
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { useAppStore, useBudgetStore } from '@/stores'
import { api, isApiError } from '@/services/api'
import { EmptyState, ErrorBanner, LoadingState } from '@/components/ui/async-state'
import { formatCompact, formatCost } from '@/lib/utils'
import type { BudgetPeriod, BudgetScope, DashboardSummary } from '@/types'

const BUDGET_SCOPES: { id: BudgetScope; label: string }[] = [
  { id: 'global', label: 'Global' },
  { id: 'project', label: 'Project' },
  { id: 'workflow', label: 'Workflow' },
  { id: 'agent', label: 'Agent' },
  { id: 'request', label: 'Per Request' },
]

export default function DashboardsPage() {
  const { metrics, setMetrics } = useAppStore()
  const { budgets, setBudgets, upsertBudget } = useBudgetStore()

  const [summary, setSummary] = useState<DashboardSummary | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [showNewBudget, setShowNewBudget] = useState(false)
  const [scopeType, setScopeType] = useState<BudgetScope>('global')
  const [scopeId, setScopeId] = useState('global')
  const [limitUsd, setLimitUsd] = useState('10.00')
  const [period, setPeriod] = useState<BudgetPeriod>('daily')
  const [hardLimit, setHardLimit] = useState(true)
  const [savingBudget, setSavingBudget] = useState(false)

  const loadDashboard = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [metricsData, modelUsage, budgetsList] = await Promise.all([
        api.dashboards.getMetrics(),
        api.models.getUsage().catch(() => api.dashboards.getUsage().catch(() => [])),
        api.budgets.list().catch(() => []),
      ])
      setSummary({ metrics: metricsData, usage: modelUsage })
      setMetrics(metricsData)
      setBudgets(budgetsList)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to load dashboard metrics')
    } finally {
      setLoading(false)
    }
  }, [setBudgets, setMetrics])

  useEffect(() => {
    void loadDashboard()
  }, [loadDashboard])

  const handleCreateBudget = async (e: React.FormEvent) => {
    e.preventDefault()
    const parsedLimit = Number(limitUsd)
    if (Number.isNaN(parsedLimit) || parsedLimit <= 0 || savingBudget) return
    setSavingBudget(true)
    setError(null)
    try {
      const created = await api.budgets.create({
        scopeType,
        scopeId: scopeId.trim() || scopeType,
        limitUsd: parsedLimit,
        period,
        hardLimit,
      })
      upsertBudget(created)
      setShowNewBudget(false)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to save budget')
    } finally {
      setSavingBudget(false)
    }
  }

  const m = metrics ?? summary?.metrics

  const metricCards = [
    { label: 'CPU Usage', value: `${m?.cpuPercent ?? 0}%`, icon: Cpu, color: 'var(--accent-cyan)' },
    { label: 'Memory', value: `${m?.memoryPercent ?? 0}%`, icon: Activity, color: 'var(--accent-emerald)' },
    { label: 'Tokens Today', value: formatCompact(m?.totalTokensToday ?? 0), icon: Zap, color: 'var(--accent-amber)' },
    { label: 'Cost Today', value: formatCost(m?.totalCostToday ?? 0), icon: DollarSign, color: 'var(--accent-rose)' },
    { label: 'Avg Latency', value: `${m?.avgLatencyMs ?? 0}ms`, icon: Clock, color: 'var(--accent-indigo)' },
    { label: 'Requests', value: formatCompact(m?.requestsToday ?? 0), icon: TrendingUp, color: 'var(--accent-purple)' },
    { label: 'Memories', value: formatCompact(m?.memoryCount ?? 0), icon: Database, color: 'var(--accent-cyan)' },
    { label: 'Active Agents', value: `${m?.activeAgents ?? 0}`, icon: Users, color: 'var(--accent-emerald)' },
  ]

  return (
    <div className="h-full flex flex-col gap-3 overflow-y-auto pr-1">
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div>
          <h1 className="text-heading" style={{ color: 'var(--text-primary)' }}>
            System Dashboard
          </h1>
          <p className="text-caption mt-0.5">
            Live telemetry, model usage & 5-scope cost budgets
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={() => setShowNewBudget((v) => !v)}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium"
            style={{
              background: 'var(--accent-indigo)',
              color: '#fff',
              border: 'none',
              cursor: 'pointer',
            }}
          >
            <Plus size={12} /> Configure Budget
          </button>
          <button
            onClick={() => void loadDashboard()}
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
      </div>

      {error && <ErrorBanner message={error} onRetry={() => void loadDashboard()} />}

      {showNewBudget && (
        <form onSubmit={handleCreateBudget} className="glass-panel p-3 flex items-center gap-2 flex-wrap">
          <select
            value={scopeType}
            onChange={(e) => {
              const next = e.target.value as BudgetScope
              setScopeType(next)
              if (next === 'global') setScopeId('global')
            }}
            className="px-2.5 py-1.5 rounded-lg text-xs"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-primary)',
            }}
          >
            {BUDGET_SCOPES.map((s) => (
              <option key={s.id} value={s.id}>
                {s.label}
              </option>
            ))}
          </select>

          <input
            type="text"
            value={scopeId}
            onChange={(e) => setScopeId(e.target.value)}
            placeholder="Scope target ID (e.g. global, coder)"
            className="px-3 py-1.5 rounded-lg text-xs w-44"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-primary)',
            }}
          />

          <input
            type="number"
            step="0.01"
            min="0.01"
            value={limitUsd}
            onChange={(e) => setLimitUsd(e.target.value)}
            placeholder="Limit USD"
            className="px-3 py-1.5 rounded-lg text-xs w-28"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-primary)',
            }}
            required
          />

          <select
            value={period}
            onChange={(e) => setPeriod(e.target.value as BudgetPeriod)}
            className="px-2.5 py-1.5 rounded-lg text-xs"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-primary)',
            }}
          >
            <option value="per_request">Per Request</option>
            <option value="daily">Daily</option>
            <option value="monthly">Monthly</option>
            <option value="total">Total</option>
          </select>

          <label className="flex items-center gap-1.5 text-xs" style={{ color: 'var(--text-secondary)' }}>
            <input
              type="checkbox"
              checked={hardLimit}
              onChange={(e) => setHardLimit(e.target.checked)}
            />
            Hard Limit
          </label>

          <button
            type="submit"
            disabled={savingBudget}
            className="px-3 py-1.5 rounded-lg text-xs font-medium"
            style={{ background: 'var(--accent-indigo)', color: '#fff', border: 'none', cursor: 'pointer' }}
          >
            {savingBudget ? 'Saving...' : 'Save Budget'}
          </button>
          <button
            type="button"
            onClick={() => setShowNewBudget(false)}
            className="p-1.5"
            style={{ background: 'transparent', border: 'none', color: 'var(--text-muted)', cursor: 'pointer' }}
          >
            <X size={14} />
          </button>
        </form>
      )}

      {loading && !m ? (
        <LoadingState label="Loading system metrics..." />
      ) : (
        <>
          <div className="grid grid-cols-4 gap-3">
            {metricCards.map((metric, i) => {
              const Icon = metric.icon
              return (
                <motion.div
                  key={metric.label}
                  className="glass-panel p-4"
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: i * 0.03 }}
                >
                  <div className="flex items-center justify-between mb-3">
                    <div
                      className="w-8 h-8 rounded-lg flex items-center justify-center"
                      style={{
                        background: `${metric.color}15`,
                        border: `1px solid ${metric.color}20`,
                      }}
                    >
                      <Icon size={16} style={{ color: metric.color }} />
                    </div>
                  </div>
                  <p
                    className="text-xl font-bold tabular-nums"
                    style={{ color: 'var(--text-primary)', fontFamily: 'var(--font-mono)' }}
                  >
                    {metric.value}
                  </p>
                  <p className="text-[11px] mt-0.5" style={{ color: 'var(--text-muted)' }}>
                    {metric.label}
                  </p>
                </motion.div>
              )
            })}
          </div>

          {/* ── 5-Scope Budget Allocation & Utilization ──────── */}
          <div className="glass-panel p-4">
            <div className="flex items-center justify-between mb-3">
              <div className="flex items-center gap-2">
                <Wallet size={14} style={{ color: 'var(--accent-amber)' }} />
                <h3 className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                  Budget Allocation Across Scopes
                </h3>
              </div>
              <span className="text-[10px]" style={{ color: 'var(--text-ghost)', fontFamily: 'var(--font-mono)' }}>
                {budgets.length} configured
              </span>
            </div>

            {budgets.length === 0 ? (
              <p className="text-xs py-4 text-center" style={{ color: 'var(--text-muted)' }}>
                No budgets configured yet. Click Configure Budget to enforce spend caps.
              </p>
            ) : (
              <div className="grid grid-cols-5 gap-2.5">
                {BUDGET_SCOPES.map((scope) => {
                  const scopeBudgets = budgets.filter((b) => b.scopeType === scope.id)
                  const totalLimit = scopeBudgets.reduce((sum, b) => sum + b.limitUsd, 0)
                  const totalSpent = scopeBudgets.reduce((sum, b) => sum + b.spentUsd, 0)
                  const pct = totalLimit > 0 ? Math.min(100, Math.round((totalSpent / totalLimit) * 100)) : 0
                  const hasHardLimit = scopeBudgets.some((b) => b.hardLimit)

                  return (
                    <div
                      key={scope.id}
                      className="p-3 rounded-lg space-y-2"
                      style={{ background: 'var(--bg-hover)', border: '1px solid var(--border-subtle)' }}
                    >
                      <div className="flex items-center justify-between">
                        <span className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                          {scope.label}
                        </span>
                        {hasHardLimit && (
                          <span title="Hard limit enforced">
                            <ShieldAlert size={11} style={{ color: 'var(--accent-amber)' }} />
                          </span>
                        )}
                      </div>
                      <p
                        className="text-xs tabular-nums"
                        style={{ color: 'var(--text-secondary)', fontFamily: 'var(--font-mono)' }}
                      >
                        {scopeBudgets.length > 0
                          ? `${formatCost(totalSpent)} / ${formatCost(totalLimit)}`
                          : 'Unset'}
                      </p>
                      <div className="h-1.5 rounded-full overflow-hidden" style={{ background: 'var(--bg-active)' }}>
                        <div
                          className="h-full rounded-full transition-all"
                          style={{
                            width: `${pct}%`,
                            background:
                              pct >= 90
                                ? 'var(--accent-rose)'
                                : pct >= 70
                                  ? 'var(--accent-amber)'
                                  : 'var(--accent-emerald)',
                          }}
                        />
                      </div>
                    </div>
                  )
                })}
              </div>
            )}
          </div>

          {/* ── Charts: Tokens & Cost Breakdown by Model ───── */}
          <div className="grid grid-cols-2 gap-3 min-h-[240px]">
            <div className="glass-panel p-4 flex flex-col">
              <h3 className="text-xs font-medium mb-3" style={{ color: 'var(--text-secondary)' }}>
                Token Usage by Model
              </h3>
              {summary?.usage && summary.usage.length > 0 ? (
                <div className="flex-1 min-h-[180px]">
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={summary.usage}>
                      <XAxis dataKey="modelId" stroke="#6b7280" fontSize={10} />
                      <YAxis stroke="#6b7280" fontSize={10} />
                      <Tooltip />
                      <Area
                        type="monotone"
                        dataKey="tokensUsed"
                        stroke="#6366f1"
                        fill="rgba(99,102,241,0.2)"
                      />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>
              ) : (
                <EmptyState
                  title="No token history recorded yet"
                  description="Token usage series will populate as chats and agents execute."
                  icon={<BarChart3 size={16} />}
                />
              )}
            </div>

            <div className="glass-panel p-4 flex flex-col">
              <h3 className="text-xs font-medium mb-3" style={{ color: 'var(--text-secondary)' }}>
                Cost (USD) & Runs by Model
              </h3>
              {summary?.usage && summary.usage.length > 0 ? (
                <div className="flex-1 min-h-[180px]">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={summary.usage}>
                      <XAxis dataKey="modelId" stroke="#6b7280" fontSize={10} />
                      <YAxis stroke="#6b7280" fontSize={10} />
                      <Tooltip />
                      <Bar dataKey="costUsd" fill="#22d3ee" radius={[4, 4, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              ) : (
                <EmptyState
                  title="No model cost telemetry"
                  description="Run agents or routed chats to record per-model spend."
                  icon={<Cpu size={16} />}
                />
              )}
            </div>
          </div>
        </>
      )}
    </div>
  )
}
