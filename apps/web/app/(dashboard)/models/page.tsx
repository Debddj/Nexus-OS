'use client'

import { useState } from 'react'
import { motion } from 'framer-motion'
import { useModelStore } from '@/stores'
import {
  Cpu, Activity, DollarSign, Clock, Zap, CheckCircle2,
  XCircle, AlertCircle, Settings2, RefreshCw, ChevronRight,
} from 'lucide-react'
import { getProviderColor, getProviderName, formatCost, formatCompact, cn } from '@/lib/utils'
import type { ModelConfig } from '@/types'

// Default model data for display before backend connection
const defaultModels: Partial<ModelConfig>[] = [
  {
    id: 'gpt-4o', provider: 'openai', displayName: 'GPT-4o',
    capabilities: ['chat', 'code', 'vision', 'tools', 'streaming', 'json_mode'],
    contextWindow: 128000, costPer1kInput: 0.0025, costPer1kOutput: 0.01,
    isEnabled: true, isLocal: false, status: 'online', latencyMs: 420,
  },
  {
    id: 'gpt-4o-mini', provider: 'openai', displayName: 'GPT-4o Mini',
    capabilities: ['chat', 'code', 'tools', 'streaming', 'json_mode'],
    contextWindow: 128000, costPer1kInput: 0.00015, costPer1kOutput: 0.0006,
    isEnabled: true, isLocal: false, status: 'online', latencyMs: 280,
  },
  {
    id: 'o3', provider: 'openai', displayName: 'o3',
    capabilities: ['chat', 'code', 'reasoning', 'tools'],
    contextWindow: 200000, costPer1kInput: 0.01, costPer1kOutput: 0.04,
    isEnabled: true, isLocal: false, status: 'online', latencyMs: 3200,
  },
  {
    id: 'claude-opus-4', provider: 'anthropic', displayName: 'Claude Opus 4',
    capabilities: ['chat', 'code', 'vision', 'reasoning', 'tools', 'streaming'],
    contextWindow: 200000, costPer1kInput: 0.015, costPer1kOutput: 0.075,
    isEnabled: true, isLocal: false, status: 'online', latencyMs: 1800,
  },
  {
    id: 'claude-sonnet-4', provider: 'anthropic', displayName: 'Claude Sonnet 4',
    capabilities: ['chat', 'code', 'vision', 'tools', 'streaming'],
    contextWindow: 200000, costPer1kInput: 0.003, costPer1kOutput: 0.015,
    isEnabled: true, isLocal: false, status: 'online', latencyMs: 650,
  },
  {
    id: 'claude-haiku-3.5', provider: 'anthropic', displayName: 'Claude 3.5 Haiku',
    capabilities: ['chat', 'code', 'tools', 'streaming'],
    contextWindow: 200000, costPer1kInput: 0.0008, costPer1kOutput: 0.004,
    isEnabled: true, isLocal: false, status: 'online', latencyMs: 190,
  },
  {
    id: 'llama3.2', provider: 'ollama', displayName: 'Llama 3.2',
    capabilities: ['chat', 'code', 'streaming'],
    contextWindow: 128000, costPer1kInput: 0, costPer1kOutput: 0,
    isEnabled: true, isLocal: true, status: 'offline', latencyMs: undefined,
  },
  {
    id: 'qwen2.5-coder', provider: 'ollama', displayName: 'Qwen 2.5 Coder',
    capabilities: ['chat', 'code', 'streaming'],
    contextWindow: 32000, costPer1kInput: 0, costPer1kOutput: 0,
    isEnabled: true, isLocal: true, status: 'offline', latencyMs: undefined,
  },
  {
    id: 'deepseek-r1', provider: 'ollama', displayName: 'DeepSeek R1 (8B)',
    capabilities: ['chat', 'code', 'reasoning', 'streaming'],
    contextWindow: 64000, costPer1kInput: 0, costPer1kOutput: 0,
    isEnabled: true, isLocal: true, status: 'offline', latencyMs: undefined,
  },
  {
    id: 'hermes3', provider: 'ollama', displayName: 'Hermes 3',
    capabilities: ['chat', 'tools', 'streaming'],
    contextWindow: 128000, costPer1kInput: 0, costPer1kOutput: 0,
    isEnabled: false, isLocal: true, status: 'unknown', latencyMs: undefined,
  },
  {
    id: 'codex', provider: 'openai', displayName: 'Codex Mini',
    capabilities: ['code', 'tools'],
    contextWindow: 192000, costPer1kInput: 0.0015, costPer1kOutput: 0.006,
    isEnabled: true, isLocal: false, status: 'online', latencyMs: 5800,
  },
]

const containerVariants = {
  hidden: { opacity: 0 },
  visible: { opacity: 1, transition: { staggerChildren: 0.04 } },
}

const itemVariants = {
  hidden: { opacity: 0, y: 12 },
  visible: { opacity: 1, y: 0, transition: { duration: 0.35, ease: [0.16, 1, 0.3, 1] as const } },
}

export default function ModelsPage() {
  const { models: storeModels } = useModelStore()
  const [selectedId, setSelectedId] = useState<string | null>(null)

  const models = storeModels.length > 0 ? storeModels : (defaultModels as ModelConfig[])
  const selectedModel = models.find((m) => m.id === selectedId)

  const providers = [...new Set(models.map((m) => m.provider))]
  const onlineCount = models.filter((m) => m.status === 'online').length

  return (
    <div className="h-full flex gap-3">
      {/* ── Model Grid ────────────────────────────────────── */}
      <div className="flex-1 flex flex-col gap-3 overflow-y-auto">
        {/* Header */}
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-heading" style={{ color: 'var(--text-primary)' }}>
              Model Hub
            </h1>
            <p className="text-caption mt-0.5">
              {onlineCount} of {models.length} models online
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition-colors"
              style={{
                background: 'var(--bg-hover)',
                border: '1px solid var(--border-default)',
                color: 'var(--text-secondary)',
                cursor: 'pointer',
              }}
            >
              <RefreshCw size={12} />
              Health Check
            </button>
          </div>
        </div>

        {/* Group by provider */}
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
                  {models.filter((m) => m.provider === provider).length}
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
                      className={cn(
                        'glass-panel p-3 cursor-pointer transition-all group',
                      )}
                      style={{
                        borderColor: selectedId === model.id
                          ? 'var(--border-active)'
                          : 'var(--border-default)',
                      }}
                      whileHover={{ scale: 1.01, borderColor: 'var(--border-strong)' }}
                    >
                      {/* Status + Name */}
                      <div className="flex items-center justify-between mb-2">
                        <div className="flex items-center gap-2">
                          <div className={cn('status-dot', model.status)} />
                          <span className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                            {model.displayName}
                          </span>
                        </div>
                        {model.isLocal && (
                          <span className="text-[9px] px-1.5 py-0.5 rounded-full"
                                style={{
                                  background: 'var(--accent-emerald-glow)',
                                  color: 'var(--accent-emerald)',
                                  border: '1px solid rgba(52,211,153,0.2)',
                                }}>
                            LOCAL
                          </span>
                        )}
                      </div>

                      {/* Capabilities */}
                      <div className="flex flex-wrap gap-1 mb-3">
                        {model.capabilities?.slice(0, 4).map((cap) => (
                          <span
                            key={cap}
                            className="text-[9px] px-1.5 py-0.5 rounded"
                            style={{
                              background: 'var(--bg-hover)',
                              color: 'var(--text-ghost)',
                            }}
                          >
                            {cap}
                          </span>
                        ))}
                      </div>

                      {/* Metrics */}
                      <div className="grid grid-cols-2 gap-2">
                        <div>
                          <p className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>Latency</p>
                          <p className="text-xs tabular-nums font-medium"
                             style={{ color: 'var(--text-secondary)', fontFamily: 'var(--font-mono)' }}>
                            {model.latencyMs ? `${model.latencyMs}ms` : '—'}
                          </p>
                        </div>
                        <div>
                          <p className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>Context</p>
                          <p className="text-xs tabular-nums font-medium"
                             style={{ color: 'var(--text-secondary)', fontFamily: 'var(--font-mono)' }}>
                            {model.contextWindow ? formatCompact(model.contextWindow) : '—'}
                          </p>
                        </div>
                        <div>
                          <p className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>Input</p>
                          <p className="text-xs tabular-nums font-medium"
                             style={{ color: 'var(--text-secondary)', fontFamily: 'var(--font-mono)' }}>
                            {model.costPer1kInput !== undefined
                              ? model.costPer1kInput === 0 ? 'Free' : formatCost(model.costPer1kInput) + '/1K'
                              : '—'}
                          </p>
                        </div>
                        <div>
                          <p className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>Output</p>
                          <p className="text-xs tabular-nums font-medium"
                             style={{ color: 'var(--text-secondary)', fontFamily: 'var(--font-mono)' }}>
                            {model.costPer1kOutput !== undefined
                              ? model.costPer1kOutput === 0 ? 'Free' : formatCost(model.costPer1kOutput) + '/1K'
                              : '—'}
                          </p>
                        </div>
                      </div>
                    </motion.div>
                  ))}
              </div>
            </div>
          ))}
        </motion.div>
      </div>

      {/* ── Model Detail Panel ────────────────────────────── */}
      {selectedModel && (
        <motion.div
          className="w-80 glass-panel p-4 overflow-y-auto"
          initial={{ opacity: 0, x: 20 }}
          animate={{ opacity: 1, x: 0 }}
          transition={{ duration: 0.2 }}
        >
          <div className="flex items-center justify-between mb-4">
            <div className="flex items-center gap-2">
              <div
                className="w-3 h-3 rounded-full"
                style={{ background: getProviderColor(selectedModel.provider) }}
              />
              <h3 className="text-subheading" style={{ color: 'var(--text-primary)' }}>
                {selectedModel.displayName}
              </h3>
            </div>
            <div className={cn('status-dot', selectedModel.status)} />
          </div>

          <div className="space-y-4">
            {/* Status */}
            <div>
              <label className="text-[10px] uppercase tracking-wider font-medium"
                     style={{ color: 'var(--text-ghost)' }}>Status</label>
              <div className="flex items-center gap-2 mt-1">
                {selectedModel.status === 'online' ? (
                  <CheckCircle2 size={14} style={{ color: 'var(--status-online)' }} />
                ) : selectedModel.status === 'offline' ? (
                  <XCircle size={14} style={{ color: 'var(--status-offline)' }} />
                ) : (
                  <AlertCircle size={14} style={{ color: 'var(--status-warning)' }} />
                )}
                <span className="text-xs" style={{ color: 'var(--text-secondary)' }}>
                  {selectedModel.status.charAt(0).toUpperCase() + selectedModel.status.slice(1)}
                </span>
              </div>
            </div>

            {/* Provider */}
            <div>
              <label className="text-[10px] uppercase tracking-wider font-medium"
                     style={{ color: 'var(--text-ghost)' }}>Provider</label>
              <p className="text-xs mt-1" style={{ color: 'var(--text-secondary)' }}>
                {getProviderName(selectedModel.provider)}
                {selectedModel.isLocal && ' (Local)'}
              </p>
            </div>

            {/* Capabilities */}
            <div>
              <label className="text-[10px] uppercase tracking-wider font-medium"
                     style={{ color: 'var(--text-ghost)' }}>Capabilities</label>
              <div className="flex flex-wrap gap-1 mt-1">
                {selectedModel.capabilities?.map((cap) => (
                  <span key={cap} className="text-[10px] px-2 py-0.5 rounded-full"
                        style={{
                          background: 'var(--accent-indigo-glow)',
                          color: 'var(--accent-indigo-light)',
                          border: '1px solid rgba(99,102,241,0.2)',
                        }}>
                    {cap}
                  </span>
                ))}
              </div>
            </div>

            {/* Metrics */}
            <div>
              <label className="text-[10px] uppercase tracking-wider font-medium"
                     style={{ color: 'var(--text-ghost)' }}>Metrics</label>
              <div className="mt-1 space-y-2">
                {[
                  { label: 'Context Window', value: selectedModel.contextWindow ? formatCompact(selectedModel.contextWindow) + ' tokens' : '—', icon: Zap },
                  { label: 'Latency', value: selectedModel.latencyMs ? `${selectedModel.latencyMs}ms` : '—', icon: Clock },
                  { label: 'Input Cost', value: selectedModel.costPer1kInput === 0 ? 'Free' : formatCost(selectedModel.costPer1kInput || 0) + '/1K tokens', icon: DollarSign },
                  { label: 'Output Cost', value: selectedModel.costPer1kOutput === 0 ? 'Free' : formatCost(selectedModel.costPer1kOutput || 0) + '/1K tokens', icon: DollarSign },
                ].map((metric) => {
                  const Icon = metric.icon
                  return (
                    <div key={metric.label} className="flex items-center justify-between p-2 rounded-lg"
                         style={{ background: 'var(--bg-hover)' }}>
                      <div className="flex items-center gap-2">
                        <Icon size={12} style={{ color: 'var(--text-ghost)' }} />
                        <span className="text-xs" style={{ color: 'var(--text-muted)' }}>{metric.label}</span>
                      </div>
                      <span className="text-xs font-medium tabular-nums"
                            style={{ color: 'var(--text-primary)', fontFamily: 'var(--font-mono)' }}>
                        {metric.value}
                      </span>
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
