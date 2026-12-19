'use client'

import { useCallback, useEffect, useState } from 'react'
import {
  AlertTriangle,
  Brain,
  CheckCircle2,
  GitMerge,
  Loader2,
  Play,
  RefreshCw,
  ShieldAlert,
} from 'lucide-react'
import { api, isApiError } from '@/services/api'
import { useOrchestrationStore } from '@/stores'
import { formatRelativeTime } from '@/lib/utils'
import type { IntentClassifyResult, OrchestrationRun } from '@/types'

function statusColor(status: string): string {
  if (status === 'completed') return 'var(--accent-emerald)'
  if (status === 'waiting_human_input' || status === 'waiting_approval') return 'var(--accent-amber)'
  if (status === 'failed' || status === 'cancelled') return 'var(--accent-rose)'
  return 'var(--accent-cyan)'
}

export function OrchestrationPanel() {
  const { runs, setRuns, upsertRun, activeThreadId, setActiveThreadId, liveStatus } =
    useOrchestrationStore()
  const [prompt, setPrompt] = useState('')
  const [preview, setPreview] = useState<IntentClassifyResult | null>(null)
  const [clarificationText, setClarificationText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const loadRuns = useCallback(async () => {
    try {
      const list = await api.orchestration.listRuns(12)
      setRuns(list)
      if (!activeThreadId && list.length > 0) {
        setActiveThreadId(list[0].threadId)
      }
    } catch {
      // Keep panel quiet if user has no runs yet or API is offline
    }
  }, [activeThreadId, setActiveThreadId, setRuns])

  useEffect(() => {
    void loadRuns()
  }, [loadRuns])

  const handleClassify = async () => {
    if (!prompt.trim()) return
    setError(null)
    try {
      const res = await api.orchestration.classify(prompt.trim())
      setPreview(res)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to classify intent')
    }
  }

  const handleStart = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!prompt.trim() || busy) return
    setBusy(true)
    setError(null)
    try {
      const run = await api.orchestration.startRun({
        userRequest: prompt.trim(),
        source: 'chat',
      })
      upsertRun(run)
      setActiveThreadId(run.threadId)
      setPrompt('')
      setPreview(null)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to start orchestration run')
    } finally {
      setBusy(false)
    }
  }

  const handleResume = async (
    run: OrchestrationRun,
    payload: {
      responseType: 'input' | 'approval' | 'escalation'
      answer?: string
      approved?: boolean
    }
  ) => {
    setBusy(true)
    setError(null)
    try {
      const updated = await api.orchestration.resumeRun(run.threadId, payload)
      upsertRun(updated)
      setClarificationText('')
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to resume workflow')
    } finally {
      setBusy(false)
    }
  }

  const activeRun = runs.find((r) => r.threadId === activeThreadId) || runs[0] || null
  const live = activeRun ? liveStatus[activeRun.threadId] : undefined

  return (
    <div className="glass-panel p-4 flex flex-col gap-3">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Brain size={15} style={{ color: 'var(--accent-indigo-light)' }} />
          <h3 className="text-xs font-semibold" style={{ color: 'var(--text-primary)' }}>
            Central Intelligence Orchestration
          </h3>
          <span
            className="text-[10px] px-1.5 py-0.5 rounded"
            style={{
              background: 'var(--bg-hover)',
              color: 'var(--text-muted)',
              fontFamily: 'var(--font-mono)',
            }}
          >
            LangGraph
          </span>
        </div>
        <button
          onClick={() => void loadRuns()}
          className="text-[10px] flex items-center gap-1 px-2 py-1 rounded-md"
          style={{
            background: 'var(--bg-hover)',
            color: 'var(--text-secondary)',
            border: '1px solid var(--border-default)',
            cursor: 'pointer',
          }}
        >
          <RefreshCw size={10} /> Refresh
        </button>
      </div>

      <form onSubmit={(e) => void handleStart(e)} className="flex gap-2">
        <input
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          placeholder="Ask Central Intelligence (e.g., Implement a FastAPI health endpoint)..."
          className="flex-1 text-xs px-3 py-2 rounded-lg outline-none"
          style={{
            background: 'var(--bg-hover)',
            color: 'var(--text-primary)',
            border: '1px solid var(--border-default)',
          }}
        />
        <button
          type="button"
          onClick={() => void handleClassify()}
          className="px-2.5 py-2 rounded-lg text-[11px]"
          style={{
            background: 'var(--bg-hover)',
            color: 'var(--text-secondary)',
            border: '1px solid var(--border-default)',
            cursor: 'pointer',
          }}
        >
          Classify
        </button>
        <button
          type="submit"
          disabled={busy || !prompt.trim()}
          className="px-3 py-2 rounded-lg text-[11px] font-medium flex items-center gap-1.5"
          style={{
            background: 'var(--accent-indigo)',
            color: 'white',
            border: 'none',
            cursor: busy ? 'wait' : 'pointer',
            opacity: !prompt.trim() ? 0.6 : 1,
          }}
        >
          {busy ? <Loader2 size={12} className="animate-spin" /> : <Play size={12} />}
          Run
        </button>
      </form>

      {preview && (
        <div
          className="p-2.5 rounded-lg text-[11px] flex flex-wrap items-center gap-2"
          style={{
            background: 'var(--accent-indigo-glow)',
            border: '1px solid rgba(99,102,241,0.25)',
            color: 'var(--text-primary)',
          }}
        >
          <span className="font-semibold">{preview.category}</span>
          <span style={{ color: 'var(--text-muted)' }}>•</span>
          <span>{preview.autonomyLevel}</span>
          <span style={{ color: 'var(--text-muted)' }}>•</span>
          <span style={{ fontFamily: 'var(--font-mono)' }}>{preview.requiredPermission}</span>
          {preview.requiresApproval && (
            <span className="px-1.5 py-0.5 rounded text-[10px]" style={{ color: 'var(--accent-amber)' }}>
              Approval required
            </span>
          )}
        </div>
      )}

      {error && (
        <div
          className="p-2 rounded-lg text-[11px] flex items-center gap-1.5"
          style={{ background: 'var(--accent-rose-glow)', color: 'var(--accent-rose)' }}
        >
          <AlertTriangle size={12} /> {error}
        </div>
      )}

      {activeRun ? (
        <div className="grid grid-cols-3 gap-3">
          <div className="col-span-1 space-y-1.5 max-h-56 overflow-y-auto">
            {runs.map((r) => (
              <button
                key={r.threadId}
                onClick={() => setActiveThreadId(r.threadId)}
                className="w-full text-left p-2 rounded-lg text-[11px]"
                style={{
                  background:
                    r.threadId === activeRun.threadId ? 'var(--bg-selected)' : 'var(--bg-hover)',
                  border:
                    r.threadId === activeRun.threadId
                      ? '1px solid var(--border-active)'
                      : '1px solid transparent',
                  cursor: 'pointer',
                }}
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="truncate font-medium" style={{ color: 'var(--text-primary)' }}>
                    {r.workflowType}
                  </span>
                  <span
                    className="text-[9px] uppercase"
                    style={{ color: statusColor(r.status), fontFamily: 'var(--font-mono)' }}
                  >
                    {r.status}
                  </span>
                </div>
                <p className="text-[10px] truncate mt-0.5" style={{ color: 'var(--text-muted)' }}>
                  {r.userRequest}
                </p>
              </button>
            ))}
          </div>

          <div
            className="col-span-2 p-3 rounded-lg flex flex-col gap-2 text-xs"
            style={{ background: 'var(--bg-hover)', border: '1px solid var(--border-default)' }}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 min-w-0">
                <GitMerge size={13} style={{ color: 'var(--accent-cyan)' }} />
                <span className="font-semibold truncate" style={{ color: 'var(--text-primary)' }}>
                  {live?.workflowType || activeRun.workflowType}
                </span>
                <span
                  className="text-[10px] px-1.5 py-0.5 rounded"
                  style={{
                    background: 'var(--bg-primary)',
                    color: statusColor(live?.status || activeRun.status),
                    fontFamily: 'var(--font-mono)',
                  }}
                >
                  node: {live?.activeNode || activeRun.activeNode}
                </span>
              </div>
              <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                {activeRun.startedAt ? formatRelativeTime(activeRun.startedAt) : ''}
              </span>
            </div>

            <p className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
              <strong>Agent:</strong> {live?.currentAgent || activeRun.currentAgent || 'supervisor'} —{' '}
              {live?.delegationReason || activeRun.delegationReason || activeRun.intent}
            </p>

            <div className="flex flex-wrap gap-3 text-[10px]" style={{ color: 'var(--text-muted)' }}>
              <span>Tasks done: {activeRun.completedTasks.length}</span>
              <span>Failed: {activeRun.failedTasks.length}</span>
              <span>Tools: {activeRun.toolInvocations.length}</span>
              <span>
                Loop: {activeRun.loopIteration}/{activeRun.maxIterations}
              </span>
            </div>

            {activeRun.status === 'waiting_human_input' && (
              <div
                className="p-2.5 rounded-lg flex flex-col gap-2"
                style={{
                  background: 'var(--accent-amber-glow)',
                  border: '1px solid rgba(251,191,36,0.3)',
                }}
              >
                <p className="text-[11px]" style={{ color: 'var(--text-primary)' }}>
                  {activeRun.clarificationQuestion || 'Clarification required'}
                </p>
                <div className="flex gap-2">
                  <input
                    value={clarificationText}
                    onChange={(e) => setClarificationText(e.target.value)}
                    placeholder="Provide clarification..."
                    className="flex-1 text-[11px] px-2.5 py-1 rounded outline-none"
                    style={{
                      background: 'var(--bg-primary)',
                      color: 'var(--text-primary)',
                      border: '1px solid var(--border-default)',
                    }}
                  />
                  <button
                    disabled={busy || !clarificationText.trim()}
                    onClick={() =>
                      void handleResume(activeRun, {
                        responseType: 'input',
                        answer: clarificationText.trim(),
                      })
                    }
                    className="px-2.5 py-1 rounded text-[11px] font-medium"
                    style={{
                      background: 'var(--accent-indigo)',
                      color: 'white',
                      border: 'none',
                      cursor: 'pointer',
                    }}
                  >
                    Resume
                  </button>
                </div>
              </div>
            )}

            {activeRun.status === 'waiting_approval' && (
              <div
                className="p-2.5 rounded-lg flex items-center justify-between gap-2"
                style={{
                  background: 'var(--accent-amber-glow)',
                  border: '1px solid rgba(251,191,36,0.3)',
                }}
              >
                <span className="text-[11px] flex items-center gap-1.5" style={{ color: 'var(--text-primary)' }}>
                  <ShieldAlert size={13} style={{ color: 'var(--accent-amber)' }} />
                  {String(activeRun.pendingInterrupt?.question || 'Approval required')}
                </span>
                <div className="flex gap-1.5">
                  <button
                    disabled={busy}
                    onClick={() =>
                      void handleResume(activeRun, { responseType: 'approval', approved: true })
                    }
                    className="px-2.5 py-1 rounded text-[11px] font-medium"
                    style={{
                      background: 'var(--accent-emerald)',
                      color: '#050508',
                      border: 'none',
                      cursor: 'pointer',
                    }}
                  >
                    Approve
                  </button>
                  <button
                    disabled={busy}
                    onClick={() =>
                      void handleResume(activeRun, { responseType: 'approval', approved: false })
                    }
                    className="px-2.5 py-1 rounded text-[11px] font-medium"
                    style={{
                      background: 'var(--accent-rose)',
                      color: 'white',
                      border: 'none',
                      cursor: 'pointer',
                    }}
                  >
                    Reject
                  </button>
                </div>
              </div>
            )}

            {activeRun.finalResponse && (
              <p className="text-[11px] flex items-start gap-1.5" style={{ color: 'var(--accent-emerald)' }}>
                <CheckCircle2 size={13} className="shrink-0 mt-0.5" />
                <span>{activeRun.finalResponse}</span>
              </p>
            )}
            {(live?.lastError || activeRun.error) && (
              <p className="text-[11px]" style={{ color: 'var(--accent-rose)' }}>
                {live?.lastError || activeRun.error}
              </p>
            )}
          </div>
        </div>
      ) : (
        <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
          No orchestration runs yet. Submit a request above to inspect intent classification,
          planning, delegation, checkpoints, and HITL interrupts.
        </p>
      )}
    </div>
  )
}
