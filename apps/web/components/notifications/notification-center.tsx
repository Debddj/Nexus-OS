'use client'

import { useAppStore } from '@/stores'
import { motion, AnimatePresence } from 'framer-motion'
import { X, Check, AlertTriangle, Info, AlertCircle } from 'lucide-react'
import { formatRelativeTime } from '@/lib/utils'

export function NotificationCenter() {
  const { notifications } = useAppStore()

  // Notification center will be toggled from the topbar bell icon
  // For now, this renders toast notifications at the bottom-right

  return (
    <div className="fixed bottom-12 right-4 flex flex-col gap-2" style={{ zIndex: 200 }}>
      <AnimatePresence mode="popLayout">
        {notifications
          .filter((n) => !n.isRead)
          .slice(0, 5)
          .map((notification) => {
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

            return (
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
                  className="p-0.5 rounded transition-colors flex-shrink-0"
                  style={{
                    color: 'var(--text-ghost)',
                    background: 'transparent',
                    border: 'none',
                    cursor: 'pointer',
                  }}
                >
                  <X size={12} />
                </button>
              </motion.div>
            )
          })}
      </AnimatePresence>
    </div>
  )
}
