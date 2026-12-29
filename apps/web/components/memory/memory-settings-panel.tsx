'use client'

import { useCallback, useEffect, useState } from 'react'
import { Check, RefreshCw, Save } from 'lucide-react'
import { api, isApiError } from '@/services/api'
import { ErrorBanner, LoadingState } from '@/components/ui/async-state'
import type { MemorySettings, MemoryType } from '@/types'

const memoryTypeOptions: Array<{ value: MemoryType; label: string }> = [
  { value: 'personal', label: 'Personal' },
  { value: 'episodic', label: 'Episodic' },
  { value: 'semantic', label: 'Semantic' },
  { value: 'procedural', label: 'Procedural' },
  { value: 'project', label: 'Project' },
]

const defaultSettings: MemorySettings = {
  autoCaptureEnabled: true,
  approvalRequired: true,
  approvalImportanceThreshold: 0.6,
  autoCaptureTypes: memoryTypeOptions.map((item) => item.value),
  minConfidence: 0.6,
  maxMemoriesPerExtraction: 5,
  retentionDays: null,
  consolidationEnabled: true,
  duplicateThreshold: 0.92,
  contradictionThreshold: 0.55,
  contradictionImportanceThreshold: 0.5,
}

const inputStyle: React.CSSProperties = {
  background: 'var(--bg-hover)',
  border: '1px solid var(--border-default)',
  color: 'var(--text-primary)',
}

function ToggleRow({
  id,
  label,
  description,
  checked,
  onChange,
}: {
  id: string
  label: string
  description: string
  checked: boolean
  onChange: (value: boolean) => void
}) {
  return (
    <div className="flex items-start justify-between gap-4 py-2">
      <div>
        <label
          htmlFor={id}
          className="text-xs font-medium block cursor-pointer"
          style={{ color: 'var(--text-primary)' }}
        >
          {label}
        </label>
        <p className="text-[11px] mt-0.5" style={{ color: 'var(--text-muted)' }}>
          {description}
        </p>
      </div>
      <input
        id={id}
        type="checkbox"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
        className="mt-0.5 h-4 w-4 cursor-pointer"
        style={{ accentColor: 'var(--accent-indigo)' }}
      />
    </div>
  )
}

function SliderRow({
  id,
  label,
  description,
  value,
  min,
  max,
  step,
  onChange,
  formatValue,
}: {
  id: string
  label: string
  description: string
  value: number
  min: number
  max: number
  step: number
  onChange: (value: number) => void
  formatValue?: (value: number) => string
}) {
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-3">
        <label
          htmlFor={id}
          className="text-xs font-medium"
          style={{ color: 'var(--text-primary)' }}
        >
          {label}
        </label>
        <span
          className="text-[11px] tabular-nums"
          style={{ color: 'var(--text-secondary)', fontFamily: 'var(--font-mono)' }}
        >
          {formatValue ? formatValue(value) : value.toFixed(2)}
        </span>
      </div>
      <input
        id={id}
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(event) => onChange(Number(event.target.value))}
        className="w-full max-w-md"
        style={{ accentColor: 'var(--accent-indigo)' }}
      />
      <p className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
        {description}
      </p>
    </div>
  )
}

export function MemorySettingsPanel() {
  const [settings, setSettings] = useState<MemorySettings>(defaultSettings)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const loadSettings = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setSettings(await api.memory.getSettings())
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to load memory settings')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadSettings()
  }, [loadSettings])

  const toggleType = (type: MemoryType, enabled: boolean) => {
    setSettings((prev) => {
      const next = new Set(prev.autoCaptureTypes)
      if (enabled) next.add(type)
      else next.delete(type)
      return { ...prev, autoCaptureTypes: Array.from(next) }
    })
  }

  const handleSave = async () => {
    setSaving(true)
    setError(null)
    setSaved(false)
    try {
      const updated = await api.memory.updateSettings({
        autoCaptureEnabled: settings.autoCaptureEnabled,
        approvalRequired: settings.approvalRequired,
        approvalImportanceThreshold: settings.approvalImportanceThreshold,
        autoCaptureTypes: settings.autoCaptureTypes,
        minConfidence: settings.minConfidence,
        maxMemoriesPerExtraction: Math.max(
          1,
          Math.min(50, Math.round(settings.maxMemoriesPerExtraction || 5))
        ),
        retentionDays: settings.retentionDays,
        consolidationEnabled: settings.consolidationEnabled,
        duplicateThreshold: settings.duplicateThreshold,
        contradictionThreshold: settings.contradictionThreshold,
        contradictionImportanceThreshold:
          settings.contradictionImportanceThreshold,
      })
      setSettings(updated)
      setSaved(true)
      setTimeout(() => setSaved(false), 2500)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to save memory settings')
    } finally {
      setSaving(false)
    }
  }

  if (loading) {
    return <LoadingState label="Loading memory settings..." />
  }

  return (
    <div className="space-y-5 max-w-2xl">
      {error && <ErrorBanner message={error} onRetry={() => void loadSettings()} />}

      <section className="space-y-1">
        <h4
          className="text-xs font-semibold uppercase tracking-wider"
          style={{ color: 'var(--text-ghost)' }}
        >
          Automatic memory capture
        </h4>
        <div className="glass-panel px-4 py-2 divide-y" style={{ borderColor: 'var(--border-subtle)' }}>
          <ToggleRow
            id="memory-auto-capture"
            label="Enable automatic extraction"
            description="Extract memories from conversations, tasks, and project knowledge after they complete."
            checked={settings.autoCaptureEnabled}
            onChange={(value) =>
              setSettings((prev) => ({ ...prev, autoCaptureEnabled: value }))
            }
          />
          <ToggleRow
            id="memory-approval-required"
            label="Require approval for important inferred memories"
            description="Inferred high-importance memories stay pending until you approve them."
            checked={settings.approvalRequired}
            onChange={(value) =>
              setSettings((prev) => ({ ...prev, approvalRequired: value }))
            }
          />
        </div>
      </section>

      <section className="space-y-3">
        <h4
          className="text-xs font-semibold uppercase tracking-wider"
          style={{ color: 'var(--text-ghost)' }}
        >
          Capture types
        </h4>
        <div className="flex flex-wrap gap-2">
          {memoryTypeOptions.map((option) => {
            const enabled = settings.autoCaptureTypes.includes(option.value)
            return (
              <label
                key={option.value}
                className="flex items-center gap-2 px-3 py-1.5 rounded-lg text-xs cursor-pointer"
                style={{
                  background: enabled ? 'var(--bg-active)' : 'var(--bg-hover)',
                  border: `1px solid ${enabled ? 'var(--border-active)' : 'var(--border-default)'}`,
                  color: enabled ? 'var(--text-primary)' : 'var(--text-muted)',
                }}
              >
                <input
                  type="checkbox"
                  checked={enabled}
                  onChange={(event) => toggleType(option.value, event.target.checked)}
                  className="h-3.5 w-3.5"
                  style={{ accentColor: 'var(--accent-indigo)' }}
                />
                {option.label}
              </label>
            )
          })}
        </div>
      </section>

      <section className="space-y-4">
        <h4
          className="text-xs font-semibold uppercase tracking-wider"
          style={{ color: 'var(--text-ghost)' }}
        >
          Thresholds
        </h4>
        <SliderRow
          id="memory-approval-threshold"
          label="Approval importance threshold"
          description="Inferred memories at or above this importance require approval."
          value={settings.approvalImportanceThreshold}
          min={0}
          max={1}
          step={0.05}
          onChange={(value) =>
            setSettings((prev) => ({
              ...prev,
              approvalImportanceThreshold: value,
            }))
          }
          formatValue={(value) => `${Math.round(value * 100)}%`}
        />
        <SliderRow
          id="memory-min-confidence"
          label="Minimum confidence"
          description="Extractions below this confidence are skipped."
          value={settings.minConfidence}
          min={0}
          max={1}
          step={0.05}
          onChange={(value) =>
            setSettings((prev) => ({ ...prev, minConfidence: value }))
          }
          formatValue={(value) => `${Math.round(value * 100)}%`}
        />
        <div className="grid grid-cols-2 gap-4 max-w-md">
          <div>
            <label
              htmlFor="memory-max-items"
              className="text-xs font-medium block mb-1.5"
              style={{ color: 'var(--text-primary)' }}
            >
              Max memories per extraction
            </label>
            <input
              id="memory-max-items"
              type="number"
              min={1}
              max={50}
              value={settings.maxMemoriesPerExtraction}
              onChange={(event) =>
                setSettings((prev) => ({
                  ...prev,
                  maxMemoriesPerExtraction: Number(event.target.value),
                }))
              }
              className="w-full px-3 py-1.5 rounded-lg text-xs"
              style={inputStyle}
            />
          </div>
          <div>
            <label
              htmlFor="memory-retention-days"
              className="text-xs font-medium block mb-1.5"
              style={{ color: 'var(--text-primary)' }}
            >
              Retention (days, blank = keep)
            </label>
            <input
              id="memory-retention-days"
              type="number"
              min={1}
              placeholder="Keep forever"
              value={settings.retentionDays ?? ''}
              onChange={(event) => {
                const raw = event.target.value.trim()
                setSettings((prev) => ({
                  ...prev,
                  retentionDays: raw === '' ? null : Math.max(1, Number(raw)),
                }))
              }}
              className="w-full px-3 py-1.5 rounded-lg text-xs"
              style={inputStyle}
            />
          </div>
        </div>
      </section>

      <section className="space-y-4">
        <h4
          className="text-xs font-semibold uppercase tracking-wider"
          style={{ color: 'var(--text-ghost)' }}
        >
          Consolidation
        </h4>
        <div className="glass-panel px-4 py-2">
          <ToggleRow
            id="memory-consolidation-enabled"
            label="Run duplicate and contradiction consolidation"
            description="Duplicates merge with sources retained; significant contradictions wait for your resolution."
            checked={settings.consolidationEnabled}
            onChange={(value) =>
              setSettings((prev) => ({ ...prev, consolidationEnabled: value }))
            }
          />
        </div>
        <SliderRow
          id="memory-duplicate-threshold"
          label="Duplicate similarity threshold"
          description="Memories at or above this similarity are treated as duplicates."
          value={settings.duplicateThreshold}
          min={0.5}
          max={1}
          step={0.01}
          onChange={(value) =>
            setSettings((prev) => ({ ...prev, duplicateThreshold: value }))
          }
        />
        <SliderRow
          id="memory-contradiction-threshold"
          label="Contradiction similarity threshold"
          description="Topic similarity required before contradiction checks are applied."
          value={settings.contradictionThreshold}
          min={0.2}
          max={1}
          step={0.01}
          onChange={(value) =>
            setSettings((prev) => ({ ...prev, contradictionThreshold: value }))
          }
        />
        <SliderRow
          id="memory-contradiction-importance"
          label="Contradiction importance threshold"
          description="Contradictions involving memories at or above this importance require user resolution."
          value={settings.contradictionImportanceThreshold}
          min={0}
          max={1}
          step={0.05}
          onChange={(value) =>
            setSettings((prev) => ({
              ...prev,
              contradictionImportanceThreshold: value,
            }))
          }
          formatValue={(value) => `${Math.round(value * 100)}%`}
        />
      </section>

      <div className="flex items-center gap-3">
        <button
          onClick={() => void handleSave()}
          disabled={saving}
          className="flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-medium"
          style={{
            background: 'var(--accent-indigo)',
            color: '#fff',
            border: 'none',
            cursor: saving ? 'wait' : 'pointer',
          }}
        >
          {saving ? <RefreshCw size={12} className="animate-spin" /> : <Save size={12} />}
          {saving ? 'Saving...' : 'Save Memory Settings'}
        </button>
        <button
          type="button"
          onClick={() => void loadSettings()}
          disabled={saving}
          className="flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs"
          style={{
            background: 'var(--bg-hover)',
            border: '1px solid var(--border-default)',
            color: 'var(--text-secondary)',
            cursor: 'pointer',
          }}
        >
          <RefreshCw size={12} /> Reload
        </button>
        {saved && (
          <span
            className="flex items-center gap-1 text-xs"
            style={{ color: 'var(--accent-emerald)' }}
          >
            <Check size={12} /> Saved
          </span>
        )}
      </div>
    </div>
  )
}

export default MemorySettingsPanel
