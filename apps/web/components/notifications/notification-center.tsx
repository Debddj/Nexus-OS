'use client'

import { AnimatePresence, motion } from 'framer-motion'
import { AlertCircle, AlertTriangle, Bell, Check, Info, Trash2, X } from 'lucide-react'
import { useAppStore } from '@/stores'
import { formatRelativeTime } from '@/lib/utils'

const levelIcon = {
  info: <Info size={14} style={{ color: 'var(--accent-cyan)' }} />,
  success: <Check size={14} style={{ color: 'var(--accent-emerald)' }} />,
  warning: <AlertTriangle size={14} style={{ color: 'var(--accent-amber)' }} />,
  error: <AlertCircle size={14} style={{ color: 'var(--accent-rose)' }} />,
}

const borderColor = {
  info: 'rgba(34, 211, 238, 0.2)',
  success: 'rgba(52, 211, 153, 0.2)',
  warning: 'rgba(251, 191, 36, 0.2)',
  error: 'rgba(251, 113, 133, 0.2)',
}

export function NotificationCenter() {
  const {
    notifications,
    markNotificationRead,
    clearNotifications,
    isNotificationDrawerOpen,
    setNotificationDrawerOpen,
  } = useAppStore()

  return (
    <>
      {/* Notification Drawer (toggled by TopBar Bell) */}
      <AnimatePresence>
        {isNotificationDrawerOpen && (
          <motion.aside
            initial={{ opacity: 0, y: -8, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -8, scale: 0.98 }}
            transition={{ duration: 0.18 }}
            className="fixed top-14 right-4 w-96 max-h-[460px] glass-panel-elevated flex flex-col overflow-hidden"
            style={{ zIndex: 210 }}
          >
            <div
              className="flex items-center justify-between px-4 py-3"
              style={{ borderBottom: '1px solid var(--border-subtle)' }}
            >
              <div className="flex items-center gap-2">
                <Bell size={14} style={{ color: 'var(--accent-indigo-light)' }} />
                <span className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                  Notifications ({notifications.length})
                </span>
              </div>
              <div className="flex items-center gap-2">
                {notifications.length > 0 && (
                  <button
                    onClick={clearNotifications}
                    className="flex items-center gap-1 text-[11px] px-2 py-0.5 rounded"
                    style={{
                      background: 'var(--bg-hover)',
                      border: '1px solid var(--border-default)',
                      color: 'var(--text-muted)',
                      cursor: 'pointer',
                    }}
                  >
                    <Trash2 size={10} /> Clear
                  </button>
                )}
                <button
                  onClick={() => setNotificationDrawerOpen(false)}
                  className="p-1 rounded"
                  style={{
                    background: 'transparent',
                    border: 'none',
                    color: 'var(--text-muted)',
                    cursor: 'pointer',
                  }}
                >
                  <X size={14} />
                </button>
              </div>
            </div>

            <div className="flex-1 overflow-y-auto p-3 space-y-2">
              {notifications.length === 0 ? (
                <div className="py-10 text-center">
                  <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
                    No live notifications yet
                  </p>
                </div>
              ) : (
                notifications.map((notification) => (
                  <div
                    key={notification.id}
                    className="flex items-start gap-2.5 p-2.5 rounded-lg"
                    style={{
                      background: notification.isRead ? 'var(--bg-hover)' : 'var(--bg-active)',
                      borderLeft: `2px solid ${borderColor[notification.level]}`,
                    }}
                  >
                    <div className="mt-0.5">{levelIcon[notification.level]}</div>
                    <div className="flex-1 min-w-0">
                      <p className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                        {notification.title}
                      </p>
                      <p className="text-[11px] mt-0.5" style={{ color: 'var(--text-muted)' }}>
                        {notification.body}
                      </p>
                      <p className="text-[10px] mt-1" style={{ color: 'var(--text-ghost)' }}>
                        {formatRelativeTime(notification.createdAt)}
                      </p>
                    </div>
                    {!notification.isRead && (
                      <button
                        onClick={() => markNotificationRead(notification.id)}
                        className="p-0.5 rounded"
                        style={{
                          background: 'transparent',
                          border: 'none',
                          color: 'var(--text-muted)',
                          cursor: 'pointer',
                        }}
                        title="Mark as read"
                      >
                        <X size={12} />
                      </button>
                    )}
                  </div>
                ))
              )}
            </div>
          </motion.aside>
        )}
      </AnimatePresence>

      {/* Bottom-right unread toast stack */}
      <div className="fixed bottom-12 right-4 flex flex-col gap-2" style={{ zIndex: 200 }}>
        <AnimatePresence mode="popLayout">
          {notifications
            .filter((n) => !n.isRead)
            .slice(0, 4)
            .map((notification) => (
              <motion.div
                key={notification.id}
                className="glass-panel-elevated flex items-start gap-3 p-3 w-80"
                style={{
                  borderLeftWidth: '2px',
                  borderLeftColor: borderColor[notification.level],
                }}
                initial={{ opacity: 0, x: 20, scale: 0.95 }}
                animate={{ opacity: 1, x: 0, scale: 1 }}
                exit={{ opacity: 0, x: 20, scale: 0.95 }}
                transition={{ type: 'spring', stiffness: 400, damping: 30 }}
                layout
              >
                <div className="mt-0.5">{levelIcon[notification.level]}</div>
                <div className="flex-1 min-w-0">
                  <p className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                    {notification.title}
                  </p>
                  <p className="text-xs mt-0.5 line-clamp-2" style={{ color: 'var(--text-muted)' }}>
                    {notification.body}
                  </p>
                  <p className="text-[10px] mt-1" style={{ color: 'var(--text-ghost)' }}>
                    {formatRelativeTime(notification.createdAt)}
                  </p>
                </div>
                <button
                  onClick={() => markNotificationRead(notification.id)}
                  className="p-0.5 rounded transition-colors flex-shrink-0"
                  style={{
                    color: 'var(--text-ghost)',
                    background: 'transparent',
                    border: 'none',
                    cursor: 'pointer',
                  }}
                  aria-label="Dismiss notification"
                >
                  <X size={12} />
                </button>
              </motion.div>
            ))}
        </AnimatePresence>
      </div>
    </>
  )
}
