'use client'

import { useAppStore } from '@/stores'
import { Search, Bell, Wifi, WifiOff } from 'lucide-react'
import { motion } from 'framer-motion'
import { useEffect, useState } from 'react'

export function TopBar() {
  const { isConnected, unreadCount, setCommandPaletteOpen, brainState } = useAppStore()
  const [currentTime, setCurrentTime] = useState('')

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
          <span className="text-xs font-medium" style={{
            color: 'var(--text-secondary)',
            fontFamily: 'var(--font-mono)',
          }}>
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
        <kbd className="text-[10px] px-1.5 py-0.5 rounded"
             style={{
               background: 'var(--bg-active)',
               border: '1px solid var(--border-default)',
               fontFamily: 'var(--font-mono)',
               color: 'var(--text-ghost)',
             }}>
          ⌘K
        </kbd>
      </button>

      {/* Right: Status indicators */}
      <div className="flex items-center gap-3">
        {/* Connection status */}
        <div className="flex items-center gap-1.5" title={isConnected ? 'Connected' : 'Disconnected'}>
          {isConnected ? (
            <Wifi size={14} style={{ color: 'var(--status-online)' }} />
          ) : (
            <WifiOff size={14} style={{ color: 'var(--status-error)' }} />
          )}
        </div>

        {/* Notifications */}
        <button
          className="relative p-1.5 rounded-lg transition-colors"
          style={{
            color: 'var(--text-muted)',
            cursor: 'pointer',
            background: 'transparent',
            border: 'none',
          }}
          title="Notifications"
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
