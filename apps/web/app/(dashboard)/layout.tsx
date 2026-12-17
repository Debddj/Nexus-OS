'use client'

import { useEffect } from 'react'
import { useRouter } from 'next/navigation'
import { Loader2 } from 'lucide-react'
import { Dock } from '@/components/ui/dock'
import { TopBar } from '@/components/ui/topbar'
import { BottomBar } from '@/components/ui/bottombar'
import { CommandPalette } from '@/components/ui/command-palette'
import { NotificationCenter } from '@/components/notifications/notification-center'
import { useAppStore } from '@/stores'
import { useAuth, useEventStream, useWebSocket } from '@/hooks'
import { api, setUnauthorizedHandler } from '@/services/api'

export default function DashboardLayout({
  children,
}: {
  children: React.ReactNode
}) {
  const router = useRouter()
  const { isCommandPaletteOpen, setCommandPaletteOpen, setMetrics } = useAppStore()
  const {
    isAuthenticated,
    isCheckingSession,
    hasCheckedSession,
    checkSession,
    clearSession,
  } = useAuth()

  // Register global 401 handler so expired sessions redirect cleanly to /login
  useEffect(() => {
    setUnauthorizedHandler(() => {
      clearSession()
      router.replace('/login')
    })
    return () => setUnauthorizedHandler(null)
  }, [clearSession, router])

  // Verify session with /api/v1/auth/me on mount
  useEffect(() => {
    if (!hasCheckedSession) {
      void checkSession()
    }
  }, [hasCheckedSession, checkSession])

  // Redirect unauthenticated users to /login once session check completes
  useEffect(() => {
    if (hasCheckedSession && !isCheckingSession && !isAuthenticated) {
      router.replace('/login')
    }
  }, [hasCheckedSession, isCheckingSession, isAuthenticated, router])

  // Start SSE + WebSocket realtime streams once authenticated
  useEventStream(isAuthenticated)
  useWebSocket(isAuthenticated)

  // Fetch initial system metrics for BottomBar once authenticated
  useEffect(() => {
    if (!isAuthenticated) return
    let cancelled = false
    api.dashboards
      .getMetrics()
      .then((metrics) => {
        if (!cancelled) setMetrics(metrics)
      })
      .catch(() => {
        // Individual pages surface API errors if backend is unavailable
      })
    return () => {
      cancelled = true
    }
  }, [isAuthenticated, setMetrics])

  // Global keyboard shortcuts
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 'k') {
        e.preventDefault()
        setCommandPaletteOpen(!isCommandPaletteOpen)
      }
      if (e.key === 'Escape' && isCommandPaletteOpen) {
        setCommandPaletteOpen(false)
      }
    }

    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [isCommandPaletteOpen, setCommandPaletteOpen])

  if (!hasCheckedSession || isCheckingSession || !isAuthenticated) {
    return (
      <div
        className="h-screen w-screen flex flex-col items-center justify-center gap-3"
        style={{ background: 'var(--bg-void)' }}
      >
        <Loader2 size={24} className="animate-spin" style={{ color: 'var(--accent-indigo)' }} />
        <p className="text-xs" style={{ color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>
          {hasCheckedSession && !isAuthenticated ? 'Redirecting to login...' : 'Verifying session...'}
        </p>
      </div>
    )
  }

  return (
    <div className="nexus-os">
      <Dock />
      <TopBar />
      <main className="nexus-main" style={{ padding: '12px' }}>
        {children}
      </main>
      <BottomBar />
      <CommandPalette />
      <NotificationCenter />
    </div>
  )
}
