'use client'

import dynamic from 'next/dynamic'
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  Eraser,
  FolderGit2,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  Square,
  Terminal as TerminalIcon,
  X,
} from 'lucide-react'
import { api, isApiError } from '@/services/api'
import { cn } from '@/lib/utils'
import type { TerminalViewportHandle } from '@/components/terminal/terminal-viewport'
import type {
  Project,
  TerminalClientFrame,
  TerminalConnectionState,
  TerminalServerFrame,
} from '@/types'

const TerminalViewport = dynamic(
  () =>
    import('@/components/terminal/terminal-viewport').then(
      (mod) => mod.TerminalViewport
    ),
  {
    ssr: false,
    loading: () => (
      <div
        className="w-full h-full flex items-center justify-center gap-2 text-xs"
        style={{ background: '#050508', color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}
      >
        <Loader2 size={14} className="animate-spin" style={{ color: 'var(--accent-indigo)' }} />
        <span>Initializing terminal viewport...</span>
      </div>
    ),
  }
)

interface TerminalTab {
  id: string
  sessionId: string
  title: string
  projectId: string
  wsUrl?: string
  hasServerSession: boolean
  connectionState: TerminalConnectionState
  lastExitCode: number | null
  lastTimedOut: boolean
  workdir: string
  rootless: boolean | null
  errorCode: string | null
  errorMessage: string | null
  fatalError: boolean
}

interface SessionRuntimeState {
  fatal: boolean
  intentionalClose: boolean
  reconnectAttempts: number
  reconnectTimer: ReturnType<typeof setTimeout> | null
}

const MAX_RECONNECT_ATTEMPTS = 3

const CONNECTION_BADGE_STYLES: Record<
  TerminalConnectionState,
  { label: string; dotColor: string; textColor: string; bg: string; border: string }
> = {
  connecting: {
    label: 'connecting',
    dotColor: 'var(--accent-amber)',
    textColor: 'var(--accent-amber)',
    bg: 'var(--accent-amber-glow)',
    border: 'rgba(251, 191, 36, 0.3)',
  },
  connected: {
    label: 'connected',
    dotColor: 'var(--accent-emerald)',
    textColor: 'var(--accent-emerald)',
    bg: 'var(--accent-emerald-glow)',
    border: 'rgba(52, 211, 153, 0.3)',
  },
  error: {
    label: 'error',
    dotColor: 'var(--accent-rose)',
    textColor: 'var(--accent-rose)',
    bg: 'var(--accent-rose-glow)',
    border: 'rgba(251, 113, 133, 0.3)',
  },
  closed: {
    label: 'closed',
    dotColor: 'var(--text-muted)',
    textColor: 'var(--text-secondary)',
    bg: 'var(--bg-hover)',
    border: 'var(--border-default)',
  },
}

export default function TerminalPage() {
  const [tabs, setTabs] = useState<TerminalTab[]>([])
  const [activeTabId, setActiveTabId] = useState<string | null>(null)
  const [projects, setProjects] = useState<Project[]>([])
  const [selectedProjectId, setSelectedProjectId] = useState<string>('default')
  const [creatingTab, setCreatingTab] = useState(false)
  const [execInput, setExecInput] = useState('')

  const tabCounterRef = useRef(0)
  const initializedRef = useRef(false)
  const socketsRef = useRef<Map<string, WebSocket>>(new Map())
  const runtimeRef = useRef<Map<string, SessionRuntimeState>>(new Map())
  const handlesRef = useRef<Map<string, TerminalViewportHandle>>(new Map())
  const pendingOutputRef = useRef<Map<string, string[]>>(new Map())

  const updateTab = useCallback((tabId: string, patch: Partial<TerminalTab>) => {
    setTabs((prev) => prev.map((t) => (t.id === tabId ? { ...t, ...patch } : t)))
  }, [])

  const writeToSession = useCallback((sessionId: string, text: string) => {
    if (!text) return
    const handle = handlesRef.current.get(sessionId)
    if (handle) {
      handle.write(text)
      return
    }
    const queue = pendingOutputRef.current.get(sessionId) ?? []
    queue.push(text)
    pendingOutputRef.current.set(sessionId, queue)
  }, [])

  const registerHandle = useCallback(
    (sessionId: string, handle: TerminalViewportHandle | null) => {
      if (handle) {
        handlesRef.current.set(sessionId, handle)
        const pending = pendingOutputRef.current.get(sessionId)
        if (pending && pending.length > 0) {
          for (const chunk of pending) {
            handle.write(chunk)
          }
          pendingOutputRef.current.delete(sessionId)
        }
      } else {
        handlesRef.current.delete(sessionId)
      }
    },
    []
  )

  const getRuntime = useCallback((tabId: string): SessionRuntimeState => {
    let runtime = runtimeRef.current.get(tabId)
    if (!runtime) {
      runtime = {
        fatal: false,
        intentionalClose: false,
        reconnectAttempts: 0,
        reconnectTimer: null,
      }
      runtimeRef.current.set(tabId, runtime)
    }
    return runtime
  }, [])

  const clearReconnectTimer = useCallback((tabId: string) => {
    const runtime = runtimeRef.current.get(tabId)
    if (runtime?.reconnectTimer) {
      clearTimeout(runtime.reconnectTimer)
      runtime.reconnectTimer = null
    }
  }, [])

  const sendClientFrame = useCallback(
    (tabId: string, frame: TerminalClientFrame): boolean => {
      const ws = socketsRef.current.get(tabId)
      if (!ws || ws.readyState !== WebSocket.OPEN) {
        return false
      }
      ws.send(JSON.stringify(frame))
      return true
    },
    []
  )

  const connectWebSocket = useCallback(
    (params: {
      tabId: string
      sessionId: string
      projectId: string
      wsUrl?: string
    }) => {
      const { tabId, sessionId, projectId, wsUrl } = params
      if (typeof window === 'undefined' || typeof WebSocket === 'undefined') {
        return
      }

      const existing = socketsRef.current.get(tabId)
      if (
        existing &&
        (existing.readyState === WebSocket.OPEN ||
          existing.readyState === WebSocket.CONNECTING)
      ) {
        return
      }

      clearReconnectTimer(tabId)
      const runtime = getRuntime(tabId)
      runtime.intentionalClose = false

      updateTab(tabId, {
        connectionState: 'connecting',
        errorCode: null,
        errorMessage: null,
      })

      const handle = handlesRef.current.get(sessionId)
      const dims = handle?.getDimensions() ?? { cols: 80, rows: 24 }
      const targetWsUrl = api.terminal.getWsUrl(sessionId, {
        projectId,
        cols: dims.cols,
        rows: dims.rows,
        interactive: true,
        wsUrl,
      })

      let ws: WebSocket
      try {
        ws = new WebSocket(targetWsUrl)
      } catch (err) {
        updateTab(tabId, {
          connectionState: 'error',
          errorCode: 'WS_INIT_ERROR',
          errorMessage:
            err instanceof Error ? err.message : 'Failed to initialize WebSocket connection',
        })
        return
      }

      socketsRef.current.set(tabId, ws)

      ws.onopen = () => {
        runtime.reconnectAttempts = 0
        updateTab(tabId, {
          connectionState: 'connected',
          errorCode: null,
          errorMessage: null,
          fatalError: false,
        })
        const activeHandle = handlesRef.current.get(sessionId)
        if (activeHandle) {
          const fitted = activeHandle.fit() ?? activeHandle.getDimensions()
          ws.send(
            JSON.stringify({
              type: 'resize',
              cols: fitted.cols,
              rows: fitted.rows,
            } satisfies TerminalClientFrame)
          )
          activeHandle.focus()
        }
      }

      ws.onmessage = (event) => {
        if (typeof event.data !== 'string') return

        let frame: TerminalServerFrame | null = null
        try {
          frame = JSON.parse(event.data) as TerminalServerFrame
        } catch {
          writeToSession(sessionId, event.data)
          return
        }

        if (!frame || typeof frame !== 'object' || !('type' in frame)) {
          return
        }

        switch (frame.type) {
          case 'connected':
            updateTab(tabId, {
              connectionState: 'connected',
              projectId: frame.project_id || projectId,
              workdir: frame.workdir || '/workspace',
              rootless: typeof frame.rootless === 'boolean' ? frame.rootless : null,
              errorCode: null,
              errorMessage: null,
              fatalError: false,
            })
            break

          case 'stdout':
            writeToSession(sessionId, frame.data)
            break

          case 'stderr':
            writeToSession(sessionId, frame.data)
            break

          case 'exit':
            updateTab(tabId, {
              lastExitCode: frame.exit_code,
              lastTimedOut: Boolean(frame.timed_out),
            })
            break

          case 'error': {
            const code = frame.code || 'TERMINAL_ERROR'
            const isFatal =
              code === 'SANDBOX_UNAVAILABLE' ||
              code === 'PERMISSION_DENIED' ||
              code === 'SESSION_OWNERSHIP_MISMATCH' ||
              code === 'APPROVAL_REQUIRED' ||
              code === 'TOOL_VALIDATION_ERROR'
            if (isFatal) {
              runtime.fatal = true
            }
            updateTab(tabId, {
              connectionState: 'error',
              errorCode: code,
              errorMessage: frame.message || 'Terminal execution error',
              fatalError: isFatal,
            })
            writeToSession(
              sessionId,
              `\r\n\x1b[31m[${code}] ${frame.message || 'Terminal error'}\x1b[0m\r\n`
            )
            break
          }

          case 'closed':
            runtime.intentionalClose = true
            updateTab(tabId, {
              connectionState: 'closed',
            })
            if (frame.reason) {
              writeToSession(
                sessionId,
                `\r\n\x1b[90m[Session closed: ${frame.reason}]\x1b[0m\r\n`
              )
            }
            break

          case 'pong':
            break
        }
      }

      ws.onerror = () => {
        // Error details and state transitions are handled cleanly in onmessage/onclose
      }

      ws.onclose = (event) => {
        if (socketsRef.current.get(tabId) === ws) {
          socketsRef.current.delete(tabId)
        }

        // Reconnect guard: NEVER auto-reconnect on 1008 policy/auth violation
        if (event.code === 1008) {
          runtime.fatal = true
          const reason =
            event.reason || 'Authentication failed or session policy violation (1008)'
          updateTab(tabId, {
            connectionState: 'error',
            errorCode: 'WS_1008_POLICY_VIOLATION',
            errorMessage: reason,
            fatalError: true,
          })
          writeToSession(
            sessionId,
            `\r\n\x1b[31m[Disconnected (1008): ${reason}]\x1b[0m\r\n`
          )
          return
        }

        // Reconnect guard: NEVER auto-reconnect after fatal SANDBOX_UNAVAILABLE or intentional close
        if (runtime.fatal || runtime.intentionalClose || event.code === 1000) {
          updateTab(tabId, {
            connectionState: runtime.fatal ? 'error' : 'closed',
          })
          return
        }

        if (runtime.reconnectAttempts < MAX_RECONNECT_ATTEMPTS) {
          runtime.reconnectAttempts += 1
          const delayMs = 1000 * 2 ** (runtime.reconnectAttempts - 1)
          updateTab(tabId, { connectionState: 'connecting' })
          runtime.reconnectTimer = setTimeout(() => {
            if (!runtime.fatal && !runtime.intentionalClose) {
              connectWebSocket({ tabId, sessionId, projectId, wsUrl })
            }
          }, delayMs)
        } else {
          updateTab(tabId, {
            connectionState: 'closed',
            errorCode: 'WS_DISCONNECTED',
            errorMessage: 'WebSocket connection closed unexpectedly. Click Reconnect to retry.',
          })
        }
      }
    },
    [clearReconnectTimer, getRuntime, updateTab, writeToSession]
  )

  const createNewTab = useCallback(
    async (projectOverride?: string) => {
      if (creatingTab) return
      setCreatingTab(true)

      const projectId = projectOverride || selectedProjectId || 'default'
      tabCounterRef.current += 1
      const index = tabCounterRef.current
      const tabId = `tab-${Date.now()}-${index}`
      const title = `Terminal ${index}`

      try {
        const session = await api.terminal.createSession({
          projectId,
          cols: 80,
          rows: 24,
        })

        const newTab: TerminalTab = {
          id: tabId,
          sessionId: session.sessionId,
          title,
          projectId: session.projectId || projectId,
          wsUrl: session.wsUrl,
          hasServerSession: true,
          connectionState: 'connecting',
          lastExitCode: null,
          lastTimedOut: false,
          workdir: session.workdir || '/workspace',
          rootless: session.rootless ?? null,
          errorCode: null,
          errorMessage: null,
          fatalError: false,
        }

        setTabs((prev) => [...prev, newTab])
        setActiveTabId(tabId)
        connectWebSocket({
          tabId,
          sessionId: session.sessionId,
          projectId: newTab.projectId,
          wsUrl: session.wsUrl,
        })
      } catch (err) {
        const errorCode = isApiError(err) ? err.code : 'SESSION_CREATE_FAILED'
        const errorMessage = isApiError(err)
          ? err.detail
          : err instanceof Error
            ? err.message
            : 'Failed to create terminal session'
        const isSandboxUnavailable =
          errorCode === 'SANDBOX_UNAVAILABLE' ||
          (isApiError(err) && err.status === 503)

        const fallbackSessionId = `unavailable-${tabId}`
        const errorTab: TerminalTab = {
          id: tabId,
          sessionId: fallbackSessionId,
          title,
          projectId,
          hasServerSession: false,
          connectionState: 'error',
          lastExitCode: null,
          lastTimedOut: false,
          workdir: '/workspace',
          rootless: null,
          errorCode: isSandboxUnavailable ? 'SANDBOX_UNAVAILABLE' : errorCode,
          errorMessage,
          fatalError: true,
        }

        const runtime = getRuntime(tabId)
        runtime.fatal = true
        setTabs((prev) => [...prev, errorTab])
        setActiveTabId(tabId)
        writeToSession(
          fallbackSessionId,
          `\x1b[31m[${errorTab.errorCode}] ${errorMessage}\x1b[0m\r\n`
        )
      } finally {
        setCreatingTab(false)
      }
    },
    [connectWebSocket, creatingTab, getRuntime, selectedProjectId, writeToSession]
  )

  const closeTab = useCallback(
    async (tab: TerminalTab) => {
      clearReconnectTimer(tab.id)
      const runtime = getRuntime(tab.id)
      runtime.intentionalClose = true

      const ws = socketsRef.current.get(tab.id)
      if (ws) {
        if (ws.readyState === WebSocket.OPEN) {
          try {
            ws.send(JSON.stringify({ type: 'terminate' } satisfies TerminalClientFrame))
          } catch {
            // Ignore send failure during close
          }
        }
        ws.close(1000, 'Tab closed')
        socketsRef.current.delete(tab.id)
      }

      runtimeRef.current.delete(tab.id)
      pendingOutputRef.current.delete(tab.sessionId)
      handlesRef.current.delete(tab.sessionId)

      setTabs((prev) => {
        const idx = prev.findIndex((t) => t.id === tab.id)
        const next = prev.filter((t) => t.id !== tab.id)
        if (activeTabId === tab.id) {
          const fallback = next[Math.max(0, idx - 1)] ?? next[0] ?? null
          setActiveTabId(fallback ? fallback.id : null)
        }
        return next
      })

      if (tab.hasServerSession) {
        try {
          await api.terminal.closeSession(tab.sessionId)
        } catch {
          // Best-effort cleanup if session already expired or closed on backend
        }
      }
    },
    [activeTabId, clearReconnectTimer, getRuntime]
  )

  const handleReconnect = useCallback(
    async (tab: TerminalTab) => {
      if (!tab.hasServerSession) {
        // Previous createSession failed (e.g. Docker was offline); replace with a fresh session
        await closeTab(tab)
        await createNewTab(tab.projectId)
        return
      }

      clearReconnectTimer(tab.id)
      const runtime = getRuntime(tab.id)
      runtime.fatal = false
      runtime.intentionalClose = false
      runtime.reconnectAttempts = 0

      connectWebSocket({
        tabId: tab.id,
        sessionId: tab.sessionId,
        projectId: tab.projectId,
        wsUrl: tab.wsUrl,
      })
    },
    [clearReconnectTimer, closeTab, connectWebSocket, createNewTab, getRuntime]
  )

  // Initial load: fetch projects + open first terminal session
  useEffect(() => {
    if (initializedRef.current) return
    initializedRef.current = true

    api.projects
      .list()
      .then((list) => {
        setProjects(list)
      })
      .catch(() => {
        // Fallback "default" workspace remains selectable
      })

    void createNewTab('default')
  }, [createNewTab])

  // Cleanup WebSockets on page unmount (keeps backend sandbox alive until idle TTL)
  useEffect(() => {
    const sockets = socketsRef.current
    const runtimes = runtimeRef.current
    return () => {
      for (const [tabId, runtime] of runtimes.entries()) {
        runtime.intentionalClose = true
        if (runtime.reconnectTimer) {
          clearTimeout(runtime.reconnectTimer)
          runtime.reconnectTimer = null
        }
        const ws = sockets.get(tabId)
        if (ws) {
          ws.close(1000, 'Page unmounted')
        }
      }
      sockets.clear()
      runtimes.clear()
    }
  }, [])

  const activeTab = tabs.find((t) => t.id === activeTabId) ?? tabs[0] ?? null

  const handleExecSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (!activeTab || !execInput.trim()) return
    const sent = sendClientFrame(activeTab.id, {
      type: 'exec',
      command: execInput.trim(),
    })
    if (sent) {
      setExecInput('')
    }
  }

  const handleSendInterrupt = () => {
    if (!activeTab) return
    sendClientFrame(activeTab.id, { type: 'signal', signal: 'SIGINT' })
    handlesRef.current.get(activeTab.sessionId)?.focus()
  }

  const handleClearViewport = () => {
    if (!activeTab) return
    handlesRef.current.get(activeTab.sessionId)?.clear()
    handlesRef.current.get(activeTab.sessionId)?.focus()
  }

  const statusBadge = activeTab
    ? CONNECTION_BADGE_STYLES[activeTab.connectionState]
    : CONNECTION_BADGE_STYLES.closed

  return (
    <div className="h-full flex flex-col gap-2.5">
      {/* Top Toolbar: Tabs + Workspace Selector + Session Status */}
      <div className="flex items-center justify-between gap-3 flex-wrap">
        {/* Tabs Strip */}
        <div className="flex items-center gap-1 overflow-x-auto min-w-0">
          {tabs.map((tab) => {
            const isSelected = activeTab?.id === tab.id
            const badge = CONNECTION_BADGE_STYLES[tab.connectionState]
            return (
              <div
                key={tab.id}
                role="tab"
                aria-selected={isSelected}
                onClick={() => setActiveTabId(tab.id)}
                className={cn(
                  'flex items-center gap-2 px-3 py-1.5 rounded-t-lg text-xs cursor-pointer select-none flex-shrink-0 transition-colors'
                )}
                style={{
                  background: isSelected ? 'var(--bg-surface)' : 'transparent',
                  color: isSelected ? 'var(--text-primary)' : 'var(--text-muted)',
                  border: isSelected
                    ? '1px solid var(--border-default)'
                    : '1px solid transparent',
                  borderBottom: 'none',
                }}
              >
                <span
                  className="w-1.5 h-1.5 rounded-full flex-shrink-0"
                  style={{ background: badge.dotColor }}
                />
                <TerminalIcon size={12} />
                <span className="font-medium">{tab.title}</span>
                <span
                  className="text-[10px] px-1.5 py-0.2 rounded"
                  style={{
                    background: 'var(--bg-hover)',
                    color: 'var(--text-muted)',
                    fontFamily: 'var(--font-mono)',
                  }}
                >
                  {tab.projectId}
                </span>
                <button
                  type="button"
                  aria-label={`Close ${tab.title}`}
                  onClick={(e) => {
                    e.stopPropagation()
                    void closeTab(tab)
                  }}
                  className="p-0.5 rounded hover:opacity-80"
                  style={{
                    background: 'transparent',
                    border: 'none',
                    color: 'var(--text-ghost)',
                    cursor: 'pointer',
                  }}
                >
                  <X size={11} />
                </button>
              </div>
            )
          })}

          <button
            type="button"
            aria-label="New terminal tab"
            title="New terminal session"
            disabled={creatingTab}
            onClick={() => void createNewTab()}
            className="flex items-center justify-center w-7 h-7 rounded-lg transition-colors flex-shrink-0"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-secondary)',
              cursor: creatingTab ? 'wait' : 'pointer',
            }}
          >
            {creatingTab ? <Loader2 size={12} className="animate-spin" /> : <Plus size={14} />}
          </button>
        </div>

        {/* Right Controls: Project Selector, Status, Exit Code, Actions */}
        <div className="flex items-center gap-2 flex-wrap">
          <div className="flex items-center gap-1.5">
            <FolderGit2 size={12} style={{ color: 'var(--text-muted)' }} />
            <select
              aria-label="Workspace project"
              value={selectedProjectId}
              onChange={(e) => setSelectedProjectId(e.target.value)}
              className="px-2.5 py-1 rounded-lg text-xs"
              style={{
                background: 'var(--bg-hover)',
                border: '1px solid var(--border-default)',
                color: 'var(--text-primary)',
                fontFamily: 'var(--font-mono)',
              }}
            >
              <option value="default">default</option>
              {projects
                .filter((p) => p.id !== 'default')
                .map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name} ({p.id})
                  </option>
                ))}
            </select>
          </div>

          {activeTab && (
            <>
              <div
                data-testid="terminal-connection-state"
                className="flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-medium"
                style={{
                  background: statusBadge.bg,
                  border: `1px solid ${statusBadge.border}`,
                  color: statusBadge.textColor,
                  fontFamily: 'var(--font-mono)',
                }}
              >
                <span
                  className="w-1.5 h-1.5 rounded-full"
                  style={{ background: statusBadge.dotColor }}
                />
                <span>{statusBadge.label}</span>
              </div>

              {activeTab.lastExitCode !== null && (
                <div
                  data-testid="terminal-exit-code"
                  className="flex items-center gap-1 px-2 py-1 rounded-lg text-[11px]"
                  style={{
                    background:
                      activeTab.lastExitCode === 0
                        ? 'var(--accent-emerald-glow)'
                        : 'var(--accent-rose-glow)',
                    border:
                      activeTab.lastExitCode === 0
                        ? '1px solid rgba(52, 211, 153, 0.3)'
                        : '1px solid rgba(251, 113, 133, 0.3)',
                    color:
                      activeTab.lastExitCode === 0
                        ? 'var(--accent-emerald)'
                        : 'var(--accent-rose)',
                    fontFamily: 'var(--font-mono)',
                  }}
                >
                  <span>exit {activeTab.lastExitCode}</span>
                  {activeTab.lastTimedOut && <span>(timeout)</span>}
                </div>
              )}

              <button
                type="button"
                onClick={handleSendInterrupt}
                disabled={activeTab.connectionState !== 'connected'}
                title="Send SIGINT (Ctrl+C)"
                className="flex items-center gap-1 px-2 py-1 rounded-lg text-[11px]"
                style={{
                  background: 'var(--bg-hover)',
                  border: '1px solid var(--border-default)',
                  color:
                    activeTab.connectionState === 'connected'
                      ? 'var(--text-secondary)'
                      : 'var(--text-ghost)',
                  cursor:
                    activeTab.connectionState === 'connected'
                      ? 'pointer'
                      : 'not-allowed',
                }}
              >
                <Square size={10} /> SIGINT
              </button>

              <button
                type="button"
                onClick={handleClearViewport}
                title="Clear terminal screen"
                className="flex items-center gap-1 px-2 py-1 rounded-lg text-[11px]"
                style={{
                  background: 'var(--bg-hover)',
                  border: '1px solid var(--border-default)',
                  color: 'var(--text-secondary)',
                  cursor: 'pointer',
                }}
              >
                <Eraser size={11} /> Clear
              </button>

              {(activeTab.connectionState === 'error' ||
                activeTab.connectionState === 'closed') && (
                <button
                  type="button"
                  onClick={() => void handleReconnect(activeTab)}
                  className="flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] font-medium"
                  style={{
                    background: 'var(--accent-indigo-glow)',
                    border: '1px solid var(--border-active)',
                    color: 'var(--accent-indigo-light)',
                    cursor: 'pointer',
                  }}
                >
                  <RefreshCw size={11} /> Reconnect
                </button>
              )}
            </>
          )}
        </div>
      </div>

      {/* Sandbox / Auth Error Banner */}
      {activeTab?.errorMessage && (
        <div
          role="alert"
          data-testid="terminal-error-banner"
          className="flex items-center justify-between gap-3 px-3.5 py-2.5 rounded-lg text-xs"
          style={{
            background: 'var(--accent-rose-glow)',
            border: '1px solid rgba(251, 113, 133, 0.35)',
            color: 'var(--accent-rose)',
          }}
        >
          <div className="flex items-center gap-2 min-w-0">
            <AlertTriangle size={14} className="flex-shrink-0" />
            <div className="min-w-0">
              <span className="font-semibold mr-1.5">
                {activeTab.errorCode === 'SANDBOX_UNAVAILABLE'
                  ? 'Docker Sandbox Unavailable:'
                  : activeTab.errorCode === 'WS_1008_POLICY_VIOLATION'
                    ? 'Terminal Authentication Error (1008):'
                    : `${activeTab.errorCode || 'Terminal Error'}:`}
              </span>
              <span>{activeTab.errorMessage}</span>
            </div>
          </div>
          <button
            type="button"
            onClick={() => void handleReconnect(activeTab)}
            className="flex items-center gap-1 px-2.5 py-1 rounded text-[11px] font-medium flex-shrink-0"
            style={{
              background: 'rgba(251, 113, 133, 0.15)',
              border: '1px solid rgba(251, 113, 133, 0.35)',
              color: 'var(--accent-rose)',
              cursor: 'pointer',
            }}
          >
            <RefreshCw size={11} /> Retry
          </button>
        </div>
      )}

      {/* Main xterm Terminal Panel */}
      <div className="flex-1 glass-panel overflow-hidden flex flex-col min-h-0">
        {tabs.length === 0 ? (
          <div className="flex-1 flex flex-col items-center justify-center gap-3 p-6 text-center">
            <TerminalIcon size={24} style={{ color: 'var(--text-ghost)' }} />
            <p className="text-xs" style={{ color: 'var(--text-secondary)' }}>
              No active sandbox terminal sessions.
            </p>
            <button
              type="button"
              onClick={() => void createNewTab()}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium"
              style={{
                background: 'var(--accent-indigo)',
                color: '#fff',
                border: 'none',
                cursor: 'pointer',
              }}
            >
              <Plus size={12} /> Open Terminal Session
            </button>
          </div>
        ) : (
          <div className="flex-1 relative min-h-0">
            {tabs.map((tab) => {
              const isSelected = activeTab?.id === tab.id
              return (
                <div
                  key={tab.id}
                  className={cn(
                    'absolute inset-0 p-1',
                    isSelected ? 'block' : 'hidden'
                  )}
                >
                  <TerminalViewport
                    sessionId={tab.sessionId}
                    isActive={isSelected}
                    registerHandle={registerHandle}
                    onData={(data) => {
                      sendClientFrame(tab.id, { type: 'input', data })
                    }}
                    onResize={(cols, rows) => {
                      sendClientFrame(tab.id, { type: 'resize', cols, rows })
                    }}
                  />
                </div>
              )
            })}
          </div>
        )}

        {/* Quick Command Exec Bar */}
        {activeTab && (
          <form
            onSubmit={handleExecSubmit}
            className="flex items-center gap-2 px-3 py-2 border-t"
            style={{
              borderColor: 'var(--border-default)',
              background: 'var(--bg-primary)',
            }}
          >
            <span
              className="text-[11px] flex-shrink-0"
              style={{ color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}
            >
              {activeTab.workdir}
              {activeTab.rootless ? ' (rootless)' : ''} $
            </span>
            <input
              type="text"
              value={execInput}
              onChange={(e) => setExecInput(e.target.value)}
              placeholder="Run command via exec frame (or type directly in terminal above)..."
              disabled={activeTab.connectionState !== 'connected'}
              className="flex-1 bg-transparent border-none outline-none text-xs"
              style={{
                color: 'var(--text-primary)',
                fontFamily: 'var(--font-mono)',
              }}
              spellCheck={false}
              autoComplete="off"
            />
            <button
              type="submit"
              disabled={
                activeTab.connectionState !== 'connected' || !execInput.trim()
              }
              className="flex items-center gap-1 px-2.5 py-1 rounded text-[11px] font-medium"
              style={{
                background:
                  activeTab.connectionState === 'connected' && execInput.trim()
                    ? 'var(--accent-indigo)'
                    : 'var(--bg-hover)',
                color:
                  activeTab.connectionState === 'connected' && execInput.trim()
                    ? '#fff'
                    : 'var(--text-ghost)',
                border: 'none',
                cursor:
                  activeTab.connectionState === 'connected' && execInput.trim()
                    ? 'pointer'
                    : 'not-allowed',
              }}
            >
              <Play size={10} /> Run
            </button>
          </form>
        )}
      </div>
    </div>
  )
}
