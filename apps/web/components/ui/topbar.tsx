'use client'

import { useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import { motion } from 'framer-motion'
import { Bell, LogOut, Search, User, Wifi, WifiOff } from 'lucide-react'
import { useAppStore } from '@/stores'
import { useAuth } from '@/hooks'

export function TopBar() {
  const router = useRouter()
  const {
    isConnected,
    unreadCount,
    setCommandPaletteOpen,
    brainState,
    isNotificationDrawerOpen,
    setNotificationDrawerOpen,
  } = useAppStore()
  const { user, logout } = useAuth()
  const [currentTime, setCurrentTime] = useState('')
  const [isLoggingOut, setIsLoggingOut] = useState(false)

  useEffect(() => {
    const update = () => {
      setCurrentTime(
        new Date().toLocaleTimeString('en-US', {
          hour: '2-digit',
          minute: '2-digit',
          hour12: false,
        })
      )
    }
    update()
    const interval = setInterval(update, 1000)
    return () => clearInterval(interval)
  }, [])

  const handleLogout = async () => {
    if (isLoggingOut) return
    setIsLoggingOut(true)
    await logout()
    router.replace('/login')
  }

  return (
    <header
      className="nexus-topbar flex items-center justify-between px-4 glass"
      style={{
        borderBottom: '1px solid var(--border-subtle)',
        zIndex: 40,
      }}
    >
      {/* Left: Brain status */}
      <div className="flex items-center gap-3">
        <div className="flex items-center gap-2">
          <motion.div
            className="w-2 h-2 rounded-full"
            style={{
              background: brainState === 'idle' ? 'var(--accent-indigo)' :
                          brainState === 'error' ? 'var(--status-error)' :
                          'var(--accent-cyan)',
            }}
            animate={brainState !== 'idle' ? {
              scale: [1, 1.3, 1],
              opacity: [1, 0.6, 1],
            } : {}}
            transition={{ duration: 1.5, repeat: Infinity }}
          />
          <span
            className="text-xs font-medium"
            style={{
              color: 'var(--text-secondary)',
              fontFamily: 'var(--font-mono)',
            }}
          >
            {brainState === 'idle' ? 'NEXUS READY' :
             brainState === 'thinking' ? 'THINKING...' :
             brainState === 'planning' ? 'PLANNING...' :
             brainState === 'executing' ? 'EXECUTING...' :
             brainState === 'retrieving' ? 'RETRIEVING...' :
             brainState === 'error' ? 'ERROR' :
             'ACTIVE'}
          </span>
        </div>
      </div>

      {/* Center: Search bar trigger */}
      <button
        onClick={() => setCommandPaletteOpen(true)}
        className="flex items-center gap-2 px-3 py-1.5 rounded-lg transition-all"
        style={{
          background: 'var(--bg-hover)',
          border: '1px solid var(--border-default)',
          color: 'var(--text-muted)',
          cursor: 'pointer',
          minWidth: '280px',
        }}
      >
        <Search size={14} />
        <span className="text-xs flex-1 text-left">Search or run command...</span>
        <kbd
          className="text-[10px] px-1.5 py-0.5 rounded"
          style={{
            background: 'var(--bg-active)',
            border: '1px solid var(--border-default)',
            fontFamily: 'var(--font-mono)',
            color: 'var(--text-ghost)',
          }}
        >
          ⌘K
        </kbd>
      </button>

      {/* Right: Status indicators & session controls */}
      <div className="flex items-center gap-3">
        {/* Connection status */}
        <div
          className="flex items-center gap-1.5"
          title={isConnected ? 'Realtime Connected' : 'Realtime Disconnected'}
        >
          {isConnected ? (
            <Wifi size={14} style={{ color: 'var(--status-online)' }} />
          ) : (
            <WifiOff size={14} style={{ color: 'var(--status-error)' }} />
          )}
        </div>

        {/* Notifications */}
        <button
          onClick={() => setNotificationDrawerOpen(!isNotificationDrawerOpen)}
          className="relative p-1.5 rounded-lg transition-colors"
          style={{
            color: isNotificationDrawerOpen ? 'var(--text-primary)' : 'var(--text-muted)',
            cursor: 'pointer',
            background: isNotificationDrawerOpen ? 'var(--bg-active)' : 'transparent',
            border: 'none',
          }}
          title="Notifications"
          aria-label="Toggle notifications"
        >
          <Bell size={16} />
          {unreadCount > 0 && (
            <motion.span
              initial={{ scale: 0 }}
              animate={{ scale: 1 }}
              className="absolute -top-0.5 -right-0.5 w-4 h-4 rounded-full text-[10px] font-bold
                         flex items-center justify-center"
              style={{ background: 'var(--accent-rose)', color: '#fff' }}
            >
              {unreadCount > 9 ? '9+' : unreadCount}
            </motion.span>
          )}
        </button>

        {/* Active user & logout */}
        {user && (
          <div
            className="hidden sm:flex items-center gap-1.5 px-2 py-1 rounded-md text-[11px]"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-subtle)',
              color: 'var(--text-secondary)',
            }}
            title={user.email}
          >
            <User size={12} style={{ color: 'var(--accent-indigo-light)' }} />
            <span className="max-w-[140px] truncate">{user.displayName || user.email}</span>
          </div>
        )}

        <button
          onClick={handleLogout}
          disabled={isLoggingOut}
          className="flex items-center gap-1 px-2 py-1 rounded-md text-[11px] transition-colors"
          style={{
            background: 'var(--bg-hover)',
            border: '1px solid var(--border-default)',
            color: 'var(--text-secondary)',
            cursor: isLoggingOut ? 'not-allowed' : 'pointer',
            opacity: isLoggingOut ? 0.6 : 1,
          }}
          title="Sign out"
          aria-label="Sign out"
        >
          <LogOut size={12} />
          <span className="hidden md:inline">Logout</span>
        </button>

        {/* Time */}
        <span
          className="text-xs tabular-nums"
          style={{ color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}
        >
          {currentTime}
        </span>
      </div>
    </header>
  )
}
