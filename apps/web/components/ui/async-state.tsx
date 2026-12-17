'use client'

import { AlertCircle, Inbox, Loader2, RefreshCw } from 'lucide-react'

export function LoadingState({ label = 'Loading...' }: { label?: string }) {
  return (
    <div className="flex flex-col items-center justify-center h-full min-h-[160px] gap-2.5">
      <Loader2 size={20} className="animate-spin" style={{ color: 'var(--accent-indigo)' }} />
      <p className="text-xs" style={{ color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>
        {label}
      </p>
    </div>
  )
}

export function ErrorBanner({
  message,
  onRetry,
}: {
  message: string
  onRetry?: () => void
}) {
  return (
    <div
      role="alert"
      className="flex items-center justify-between gap-3 px-3.5 py-2.5 rounded-lg text-xs"
      style={{
        background: 'var(--accent-rose-glow)',
        border: '1px solid rgba(251, 113, 133, 0.3)',
        color: 'var(--accent-rose)',
      }}
    >
      <div className="flex items-center gap-2 min-w-0">
        <AlertCircle size={14} className="flex-shrink-0" />
        <span className="truncate">{message}</span>
      </div>
      {onRetry && (
        <button
          onClick={onRetry}
          className="flex items-center gap-1 px-2 py-1 rounded text-[11px] font-medium flex-shrink-0"
          style={{
            background: 'rgba(251, 113, 133, 0.15)',
            border: '1px solid rgba(251, 113, 133, 0.3)',
            color: 'var(--accent-rose)',
            cursor: 'pointer',
          }}
        >
          <RefreshCw size={11} /> Retry
        </button>
      )}
    </div>
  )
}

export function EmptyState({
  title,
  description,
  icon,
  action,
}: {
  title: string
  description?: string
  icon?: React.ReactNode
  action?: React.ReactNode
}) {
  return (
    <div className="flex flex-col items-center justify-center h-full min-h-[160px] gap-2.5 text-center px-4">
      <div
        className="w-10 h-10 rounded-xl flex items-center justify-center"
        style={{
          background: 'var(--bg-hover)',
          border: '1px solid var(--border-default)',
          color: 'var(--text-ghost)',
        }}
      >
        {icon || <Inbox size={18} />}
      </div>
      <p className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
        {title}
      </p>
      {description && (
        <p className="text-[11px] max-w-xs" style={{ color: 'var(--text-muted)' }}>
          {description}
        </p>
      )}
      {action && <div className="mt-1">{action}</div>}
    </div>
  )
}
