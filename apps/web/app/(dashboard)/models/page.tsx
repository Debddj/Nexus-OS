'use client'

import { useCallback, useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import {
  AlertCircle,
  Award,
  CheckCircle2,
  Clock,
  Compass,
  Cpu,
  DollarSign,
  Eye,
  FileJson,
  GitBranch,
  Play,
  Radio,
  RefreshCw,
  Route,
  XCircle,
  Zap,
} from 'lucide-react'
import { useModelStore } from '@/stores'
import { api, isApiError } from '@/services/api'
import { EmptyState, ErrorBanner, LoadingState } from '@/components/ui/async-state'
import { cn, formatCompact, formatCost, getProviderColor, getProviderName } from '@/lib/utils'
import type { BenchmarkCategory, ModelStatus } from '@/types'

const BENCHMARK_CATEGORIES: { id: BenchmarkCategory; label: string }[] = [
  { id: 'coding', label: 'Coding' },
  { id: 'reasoning', label: 'Reasoning' },
  { id: 'tool_calling', label: 'Tool Calling' },
  { id: 'structured_outputs', label: 'Structured Outputs' },
  { id: 'error_correction', label: 'Error Correction' },
  { id: 'context_retention', label: 'Context Retention' },
]

const containerVariants = {
  hidden: { opacity: 0 },
  visible: { opacity: 1, transition: { staggerChildren: 0.04 } },
}

const itemVariants = {
  hidden: { opacity: 0, y: 12 },
  visible: { opacity: 1, y: 0, transition: { duration: 0.35, ease: [0.16, 1, 0.3, 1] as const } },
}

function getHealthDotClass(status: ModelStatus): string {
  switch (status) {
    case 'online':
    case 'configured':
    case 'local_configured':
      return 'online'
    case 'degraded':
      return 'processing'
    case 'offline':
    case 'unconfigured':
      return 'offline'
    default:
      return 'offline'
  }
}

function getHealthLabel(status: ModelStatus): string {
  return status.replace(/_/g, ' ')
}

export default function ModelsPage() {
  const {
    models,
    benchmarks,
    lastRoutingDecision,
    setModels,
    setBenchmarks,
    setLastRoutingDecision,
    updateModelStatus,
  } = useModelStore()

  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [discovering, setDiscovering] = useState(false)
  const [checkingAll, setCheckingAll] = useState(false)
  const [testingId, setTestingId] = useState<string | null>(null)
  const [runningBenchmarks, setRunningBenchmarks] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const [showRoutingPanel, setShowRoutingPanel] = useState(false)
  const [routePrompt, setRoutePrompt] = useState('')
  const [routingLoading, setRoutingLoading] = useState(false)

  const loadModelsAndBenchmarks = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [list, benchList] = await Promise.all([
        api.models.list(),
        api.models.listBenchmarks().catch(() => []),
      ])
      setModels(list)
      setBenchmarks(benchList)
      if (!selectedId && list.length > 0) {
        setSelectedId(list[0].id)
      }
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to load models')
    } finally {
      setLoading(false)
    }
  }, [selectedId, setBenchmarks, setModels])

  useEffect(() => {
    void loadModelsAndBenchmarks()
  }, [loadModelsAndBenchmarks])

  const handleDiscover = async () => {
    setDiscovering(true)
    setError(null)
    try {
      const discovered = await api.models.discover()
      setModels(discovered)
      if (!selectedId && discovered.length > 0) {
        setSelectedId(discovered[0].id)
      }
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Model discovery failed')
    } finally {
      setDiscovering(false)
    }
  }

  const handleTestModel = async (modelId: string) => {
    setTestingId(modelId)
    setError(null)
    try {
      const res = await api.models.test(modelId)
      updateModelStatus(
        modelId,
        res.status as ModelStatus,
        res.latencyMs,
        res.errorCount,
        res.error ?? null
      )
    } catch (err) {
      updateModelStatus(modelId, 'offline')
      setError(isApiError(err) ? err.detail : 'Health check failed')
    } finally {
      setTestingId(null)
    }
  }

  const handleRunHealthCheckAll = async () => {
    setCheckingAll(true)
    setError(null)
    try {
      const refreshed = await api.models.healthCheck()
      setModels(refreshed)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Health check failed')
    } finally {
      setCheckingAll(false)
    }
  }

  const handleTestRouting = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!routePrompt.trim() || routingLoading) return
    setRoutingLoading(true)
    setError(null)
    try {
      const decision = await api.models.route({ prompt: routePrompt.trim() })
      setLastRoutingDecision(decision)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Routing preview failed')
    } finally {
      setRoutingLoading(false)
    }
  }

  const handleRunBenchmarks = async (modelId: string) => {
    if (runningBenchmarks) return
    setRunningBenchmarks(true)
    setError(null)
    try {
      await api.models.runBenchmarks({ modelId })
      const updated = await api.models.listBenchmarks(modelId)
      const others = benchmarks.filter((b) => b.modelId !== modelId)
      setBenchmarks([...updated, ...others])
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Benchmark execution failed')
    } finally {
      setRunningBenchmarks(false)
    }
  }

  const selectedModel = models.find((m) => m.id === selectedId)
  const selectedModelBenchmarks = selectedModel
    ? benchmarks.filter((b) => b.modelId === selectedModel.id || b.modelId === selectedModel.modelId)
    : []

  const providers = [...new Set(models.map((m) => m.provider))]
  const onlineCount = models.filter((m) => m.status === 'online').length

  return (
    <div className="h-full flex gap-3">
      {/* ── Model Grid & Controls ─────────────────────────── */}
      <div className="flex-1 flex flex-col gap-3 overflow-y-auto">
        <div className="flex items-center justify-between flex-wrap gap-2">
          <div>
            <h1 className="text-heading" style={{ color: 'var(--text-primary)' }}>
              Model Hub
            </h1>
            <p className="text-caption mt-0.5">
              {onlineCount} online · {models.length} registered
            </p>
          </div>

          <div className="flex items-center gap-2 flex-wrap">
            <button
              onClick={() => void handleDiscover()}
              disabled={discovering}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium"
              style={{
                background: 'var(--bg-hover)',
                border: '1px solid var(--border-default)',
                color: 'var(--text-secondary)',
                cursor: discovering ? 'wait' : 'pointer',
              }}
            >
              <Compass size={12} className={discovering ? 'animate-spin' : ''} />
              Discover Models
            </button>
            <button
              onClick={() => void handleRunHealthCheckAll()}
              disabled={checkingAll}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium"
              style={{
                background: 'var(--bg-hover)',
                border: '1px solid var(--border-default)',
                color: 'var(--text-secondary)',
                cursor: checkingAll ? 'wait' : 'pointer',
              }}
            >
              <RefreshCw size={12} className={checkingAll ? 'animate-spin' : ''} />
              Run Health Check
            </button>
            <button
              onClick={() => setShowRoutingPanel((v) => !v)}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium"
              style={{
                background: showRoutingPanel ? 'var(--accent-indigo)' : 'var(--accent-indigo-glow)',
                border: '1px solid rgba(99,102,241,0.3)',
                color: showRoutingPanel ? '#fff' : 'var(--accent-indigo-light)',
                cursor: 'pointer',
              }}
            >
              <Route size={12} />
              Test Routing
            </button>
          </div>
        </div>

        {error && <ErrorBanner message={error} onRetry={() => void loadModelsAndBenchmarks()} />}

        {/* Test Routing Preview Panel */}
        {showRoutingPanel && (
          <div className="glass-panel p-4 space-y-3">
            <form onSubmit={handleTestRouting} className="flex items-center gap-2">
              <input
                type="text"
                value={routePrompt}
                onChange={(e) => setRoutePrompt(e.target.value)}
                placeholder="Enter a task prompt to preview intelligent routing (e.g. 'Refactor FastAPI async router with unit tests')..."
                className="flex-1 px-3 py-2 rounded-lg text-xs outline-none"
                style={{
                  background: 'var(--bg-hover)',
                  border: '1px solid var(--border-default)',
                  color: 'var(--text-primary)',
                }}
              />
              <button
                type="submit"
                disabled={routingLoading || !routePrompt.trim()}
                className="flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-medium"
                style={{
                  background: 'var(--accent-indigo)',
                  color: '#fff',
                  border: 'none',
                  cursor: routingLoading ? 'wait' : 'pointer',
                }}
              >
                <Play size={12} />
                {routingLoading ? 'Routing...' : 'Preview Route'}
              </button>
            </form>

            {lastRoutingDecision && (
              <div
                className="p-3 rounded-lg grid grid-cols-4 gap-3 text-xs"
                style={{ background: 'var(--bg-hover)', border: '1px solid var(--border-subtle)' }}
              >
                <div>
                  <p className="text-[10px] uppercase" style={{ color: 'var(--text-ghost)' }}>
                    Selected Model
                  </p>
                  <p className="font-semibold mt-0.5" style={{ color: 'var(--accent-cyan)' }}>
                    {lastRoutingDecision.selectedModel}
                  </p>
                </div>
                <div>
                  <p className="text-[10px] uppercase" style={{ color: 'var(--text-ghost)' }}>
                    Task Classification
                  </p>
                  <p className="font-medium mt-0.5" style={{ color: 'var(--text-primary)' }}>
                    {lastRoutingDecision.taskType}
                  </p>
                </div>
                <div>
                  <p className="text-[10px] uppercase" style={{ color: 'var(--text-ghost)' }}>
                    Est. Cost
                  </p>
                  <p
                    className="font-medium mt-0.5 tabular-nums"
                    style={{ color: 'var(--text-primary)', fontFamily: 'var(--font-mono)' }}
                  >
                    {formatCost(lastRoutingDecision.estimatedCostUsd)}
                  </p>
                </div>
                <div>
                  <p className="text-[10px] uppercase" style={{ color: 'var(--text-ghost)' }}>
                    Fallback Chain
                  </p>
                  <p className="mt-0.5 truncate" style={{ color: 'var(--text-secondary)' }}>
                    {lastRoutingDecision.fallbackChain.length > 0
                      ? lastRoutingDecision.fallbackChain.join(' → ')
                      : 'None'}
                  </p>
                </div>
                {lastRoutingDecision.reason && (
                  <div className="col-span-4 pt-2" style={{ borderTop: '1px solid var(--border-subtle)' }}>
                    <p className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                      <strong style={{ color: 'var(--text-secondary)' }}>Reason:</strong>{' '}
                      {lastRoutingDecision.reason}
                    </p>
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {loading ? (
          <LoadingState label="Loading registered models..." />
        ) : models.length === 0 ? (
          <EmptyState
            title="No models discovered"
            description="Click Discover Models to sync LiteLLM and Ollama models into the registry."
            icon={<Cpu size={18} />}
          />
        ) : (
          <motion.div variants={containerVariants} initial="hidden" animate="visible">
            {providers.map((provider) => (
              <div key={provider} className="mb-4">
                <div className="flex items-center gap-2 mb-2 px-1">
                  <div
                    className="w-2 h-2 rounded-full"
                    style={{ background: getProviderColor(provider) }}
                  />
                  <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                    {getProviderName(provider)}
                  </span>
                  <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                    {models.filter((m) => m.provider === provider && m.status === 'online').length}/
                    {models.filter((m) => m.provider === provider).length} online
                  </span>
                </div>

                <div className="grid grid-cols-3 gap-2">
                  {models
                    .filter((m) => m.provider === provider)
                    .map((model) => (
                      <motion.div
                        key={model.id}
                        variants={itemVariants}
                        onClick={() => setSelectedId(model.id)}
                        className="glass-panel p-3 cursor-pointer transition-all group"
                        style={{
                          borderColor:
                            selectedId === model.id ? 'var(--border-active)' : 'var(--border-default)',
                        }}
                        whileHover={{ scale: 1.01, borderColor: 'var(--border-strong)' }}
                      >
                        <div className="flex items-center justify-between mb-2">
                          <div className="flex items-center gap-2 min-w-0">
                            <div className={cn('status-dot flex-shrink-0', getHealthDotClass(model.status))} />
                            <span className="text-xs font-medium truncate" style={{ color: 'var(--text-primary)' }}>
                              {model.displayName}
                            </span>
                          </div>
                          {model.isLocal && (
                            <span
                              className="text-[9px] px-1.5 py-0.5 rounded-full flex-shrink-0"
                              style={{
                                background: 'var(--accent-emerald-glow)',
                                color: 'var(--accent-emerald)',
                                border: '1px solid rgba(52,211,153,0.2)',
                              }}
                            >
                              LOCAL
                            </span>
                          )}
                        </div>

                        {/* Verified support flags + capabilities */}
                        <div className="flex flex-wrap gap-1 mb-3">
                          {model.supportsStreaming && (
                            <span
                              className="text-[9px] px-1.5 py-0.5 rounded flex items-center gap-0.5"
                              style={{ background: 'var(--accent-indigo-glow)', color: 'var(--accent-indigo-light)' }}
                            >
                              <Radio size={8} /> Stream
                            </span>
                          )}
                          {model.supportsVision && (
                            <span
                              className="text-[9px] px-1.5 py-0.5 rounded flex items-center gap-0.5"
                              style={{ background: 'var(--accent-cyan-glow)', color: 'var(--accent-cyan)' }}
                            >
                              <Eye size={8} /> Vision
                            </span>
                          )}
                          {model.supportsStructuredOutput && (
                            <span
                              className="text-[9px] px-1.5 py-0.5 rounded flex items-center gap-0.5"
                              style={{ background: 'var(--accent-purple-glow)', color: 'var(--accent-purple)' }}
                            >
                              <FileJson size={8} /> JSON
                            </span>
                          )}
                          {model.capabilities?.slice(0, 3).map((cap) => (
                            <span
                              key={cap}
                              className="text-[9px] px-1.5 py-0.5 rounded"
                              style={{ background: 'var(--bg-hover)', color: 'var(--text-ghost)' }}
                            >
                              {cap}
                            </span>
                          ))}
                        </div>

                        <div className="grid grid-cols-2 gap-2">
                          <div>
                            <p className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>Health</p>
                            <p
                              className="text-xs font-medium capitalize"
                              style={{ color: 'var(--text-secondary)', fontFamily: 'var(--font-mono)' }}
                            >
                              {getHealthLabel(model.status)}
                            </p>
                          </div>
                          <div>
                            <p className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>Latency</p>
                            <p
                              className="text-xs tabular-nums font-medium"
                              style={{ color: 'var(--text-secondary)', fontFamily: 'var(--font-mono)' }}
                            >
                              {model.latencyMs !== undefined ? `${model.latencyMs}ms` : '—'}
                            </p>
                          </div>
                          <div>
                            <p className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>Errors</p>
                            <p
                              className="text-xs tabular-nums font-medium"
                              style={{
                                color: (model.errorCount ?? 0) > 0 ? 'var(--accent-rose)' : 'var(--text-secondary)',
                                fontFamily: 'var(--font-mono)',
                              }}
                            >
                              {model.errorCount ?? 0}
                            </p>
                          </div>
                          <div>
                            <p className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>In / Out 1K</p>
                            <p
                              className="text-xs tabular-nums font-medium"
                              style={{ color: 'var(--text-secondary)', fontFamily: 'var(--font-mono)' }}
                            >
                              {model.costPer1kInput === 0 && model.costPer1kOutput === 0
                                ? 'Free'
                                : `${formatCost(model.costPer1kInput)} / ${formatCost(model.costPer1kOutput)}`}
                            </p>
                          </div>
                        </div>
                      </motion.div>
                    ))}
                </div>
              </div>
            ))}
          </motion.div>
        )}
      </div>

      {/* ── Model Detail & Benchmarks Panel ───────────────── */}
      {selectedModel && (
        <motion.div
          className="w-96 glass-panel p-4 overflow-y-auto space-y-4"
          initial={{ opacity: 0, x: 20 }}
          animate={{ opacity: 1, x: 0 }}
          transition={{ duration: 0.2 }}
        >
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 min-w-0">
              <div
                className="w-3 h-3 rounded-full flex-shrink-0"
                style={{ background: getProviderColor(selectedModel.provider) }}
              />
              <h3 className="text-subheading truncate" style={{ color: 'var(--text-primary)' }}>
                {selectedModel.displayName}
              </h3>
            </div>
            <div className={cn('status-dot', getHealthDotClass(selectedModel.status))} />
          </div>

          <div className="space-y-3">
            <div className="flex items-center justify-between p-2.5 rounded-lg" style={{ background: 'var(--bg-hover)' }}>
              <div className="flex items-center gap-2">
                {selectedModel.status === 'online' ? (
                  <CheckCircle2 size={14} style={{ color: 'var(--status-online)' }} />
                ) : selectedModel.status === 'offline' || selectedModel.status === 'unconfigured' ? (
                  <XCircle size={14} style={{ color: 'var(--status-offline)' }} />
                ) : (
                  <AlertCircle size={14} style={{ color: 'var(--status-warning)' }} />
                )}
                <span className="text-xs capitalize" style={{ color: 'var(--text-primary)' }}>
                  {getHealthLabel(selectedModel.status)}
                </span>
              </div>
              <span className="text-[10px]" style={{ color: 'var(--text-ghost)', fontFamily: 'var(--font-mono)' }}>
                Errors: {selectedModel.errorCount ?? 0}
              </span>
            </div>

            {selectedModel.lastError && (
              <div
                className="p-2 rounded text-[11px]"
                style={{
                  background: 'var(--accent-rose-glow)',
                  border: '1px solid rgba(251,113,133,0.25)',
                  color: 'var(--accent-rose)',
                }}
              >
                {selectedModel.lastError}
              </div>
            )}

            <div className="grid grid-cols-2 gap-2">
              {[
                {
                  label: 'Context',
                  value: selectedModel.contextWindow ? `${formatCompact(selectedModel.contextWindow)}` : '—',
                  icon: Zap,
                },
                {
                  label: 'Latency',
                  value: selectedModel.latencyMs !== undefined ? `${selectedModel.latencyMs}ms` : '—',
                  icon: Clock,
                },
                {
                  label: 'Input / 1K',
                  value: selectedModel.costPer1kInput === 0 ? 'Free' : formatCost(selectedModel.costPer1kInput),
                  icon: DollarSign,
                },
                {
                  label: 'Output / 1K',
                  value: selectedModel.costPer1kOutput === 0 ? 'Free' : formatCost(selectedModel.costPer1kOutput),
                  icon: DollarSign,
                },
              ].map((metric) => {
                const Icon = metric.icon
                return (
                  <div key={metric.label} className="p-2 rounded-lg" style={{ background: 'var(--bg-hover)' }}>
                    <div className="flex items-center gap-1.5 text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                      <Icon size={10} /> {metric.label}
                    </div>
                    <p
                      className="text-xs font-medium mt-0.5 tabular-nums"
                      style={{ color: 'var(--text-primary)', fontFamily: 'var(--font-mono)' }}
                    >
                      {metric.value}
                    </p>
                  </div>
                )
              })}
            </div>

            {/* Verified Capability Flags */}
            <div>
              <p className="text-[10px] uppercase tracking-wider mb-1.5" style={{ color: 'var(--text-ghost)' }}>
                Verified Capabilities
              </p>
              <div className="flex flex-wrap gap-1.5">
                {[
                  { label: 'Streaming', enabled: Boolean(selectedModel.supportsStreaming) },
                  { label: 'Vision', enabled: Boolean(selectedModel.supportsVision) },
                  { label: 'Structured Output', enabled: Boolean(selectedModel.supportsStructuredOutput) },
                ].map((flag) => (
                  <span
                    key={flag.label}
                    className="text-[10px] px-2 py-0.5 rounded-full"
                    style={{
                      background: flag.enabled ? 'var(--accent-emerald-glow)' : 'var(--bg-hover)',
                      color: flag.enabled ? 'var(--accent-emerald)' : 'var(--text-ghost)',
                      border: `1px solid ${flag.enabled ? 'rgba(52,211,153,0.2)' : 'var(--border-subtle)'}`,
                    }}
                  >
                    {flag.label}: {flag.enabled ? 'Yes' : 'No'}
                  </span>
                ))}
              </div>
            </div>

            {/* Action Buttons */}
            <div className="grid grid-cols-2 gap-2">
              <button
                onClick={() => void handleTestModel(selectedModel.id)}
                disabled={testingId === selectedModel.id}
                className="flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg text-xs font-medium"
                style={{
                  background: 'var(--bg-active)',
                  color: 'var(--text-primary)',
                  border: '1px solid var(--border-default)',
                  cursor: testingId === selectedModel.id ? 'wait' : 'pointer',
                }}
              >
                <GitBranch size={12} />
                {testingId === selectedModel.id ? 'Checking...' : 'Health Check'}
              </button>
              <button
                onClick={() => void handleRunBenchmarks(selectedModel.id)}
                disabled={runningBenchmarks}
                className="flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg text-xs font-medium"
                style={{
                  background: 'var(--accent-indigo)',
                  color: '#fff',
                  border: 'none',
                  cursor: runningBenchmarks ? 'wait' : 'pointer',
                }}
              >
                <Award size={12} />
                {runningBenchmarks ? 'Running...' : 'Run Benchmarks'}
              </button>
            </div>

            {/* Benchmark Scores */}
            <div className="pt-2" style={{ borderTop: '1px solid var(--border-subtle)' }}>
              <p className="text-[10px] uppercase tracking-wider mb-2" style={{ color: 'var(--text-ghost)' }}>
                Benchmark Suite Scores
              </p>
              <div className="space-y-2">
                {BENCHMARK_CATEGORIES.map((cat) => {
                  const result = selectedModelBenchmarks.find((b) => b.category === cat.id)
                  const pct = result ? Math.round(result.score * 100) : null
                  return (
                    <div key={cat.id} className="space-y-1">
                      <div className="flex items-center justify-between text-[11px]">
                        <span style={{ color: 'var(--text-secondary)' }}>{cat.label}</span>
                        <span style={{ color: 'var(--text-primary)', fontFamily: 'var(--font-mono)' }}>
                          {pct !== null ? `${pct}% (${result?.passedCases}/${result?.totalCases})` : '—'}
                        </span>
                      </div>
                      <div
                        className="h-1.5 rounded-full overflow-hidden"
                        style={{ background: 'var(--bg-hover)' }}
                      >
                        <div
                          className="h-full rounded-full transition-all"
                          style={{
                            width: `${pct ?? 0}%`,
                            background:
                              pct !== null && pct >= 80
                                ? 'var(--accent-emerald)'
                                : pct !== null && pct >= 50
                                  ? 'var(--accent-amber)'
                                  : 'var(--accent-indigo)',
                          }}
                        />
                      </div>
                    </div>
                  )
                })}
              </div>
            </div>
          </div>
        </motion.div>
      )}
    </div>
  )
}
