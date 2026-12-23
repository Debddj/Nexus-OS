// ═══════════════════════════════════════════════════════════════
// NEXUS OS — Utility Functions
// ═══════════════════════════════════════════════════════════════

import { clsx, type ClassValue } from 'clsx'

/** Merge class names conditionally */
export function cn(...inputs: ClassValue[]) {
  return clsx(inputs)
}

/** Format a number with K/M/B suffixes */
export function formatCompact(num: number): string {
  if (num >= 1_000_000_000) return `${(num / 1_000_000_000).toFixed(1)}B`
  if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(1)}M`
  if (num >= 1_000) return `${(num / 1_000).toFixed(1)}K`
  return num.toString()
}

/** Format USD cost */
export function formatCost(cost: number): string {
  if (cost < 0.01) return `$${cost.toFixed(4)}`
  if (cost < 1) return `$${cost.toFixed(3)}`
  return `$${cost.toFixed(2)}`
}

/** Format milliseconds as human-readable duration */
export function formatDuration(ms: number): string {
  if (ms < 1000) return `${ms}ms`
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`
  if (ms < 3_600_000) return `${Math.floor(ms / 60_000)}m ${Math.floor((ms % 60_000) / 1000)}s`
  return `${Math.floor(ms / 3_600_000)}h ${Math.floor((ms % 3_600_000) / 60_000)}m`
}

/** Format relative time (e.g., "2 hours ago") */
export function formatRelativeTime(date: string | Date): string {
  const now = new Date()
  const then = new Date(date)
  const diffMs = now.getTime() - then.getTime()
  const diffSec = Math.floor(diffMs / 1000)
  const diffMin = Math.floor(diffSec / 60)
  const diffHour = Math.floor(diffMin / 60)
  const diffDay = Math.floor(diffHour / 24)

  if (diffSec < 60) return 'just now'
  if (diffMin < 60) return `${diffMin}m ago`
  if (diffHour < 24) return `${diffHour}h ago`
  if (diffDay < 30) return `${diffDay}d ago`
  return then.toLocaleDateString()
}

/** Generate a random ID */
export function generateId(): string {
  return crypto.randomUUID()
}

/** Truncate text with ellipsis */
export function truncate(text: string, maxLength: number): string {
  if (text.length <= maxLength) return text
  return text.slice(0, maxLength - 1) + '…'
}

/** Get provider display name */
export function getProviderName(provider: string): string {
  const names: Record<string, string> = {
    openai: 'OpenAI',
    anthropic: 'Anthropic',
    ollama: 'Ollama',
    google: 'Google',
    groq: 'Groq',
    mistral: 'Mistral',
    custom: 'Custom',
  }
  return names[provider] || provider
}

/** Get provider accent color */
export function getProviderColor(provider: string): string {
  const colors: Record<string, string> = {
    openai: '#10a37f',
    anthropic: '#d4a574',
    ollama: '#ffffff',
    google: '#4285f4',
    groq: '#f55036',
    mistral: '#ff7000',
    custom: '#6366f1',
  }
  return colors[provider] || '#6366f1'
}

/** Get status color CSS variable */
export function getStatusColor(status: string): string {
  switch (status) {
    case 'online':
    case 'configured':
    case 'local_configured':
    case 'success':
    case 'healthy':
    case 'idle':
    case 'ready':
    case 'active':
      return 'var(--status-online)'
    case 'offline':
    case 'unconfigured':
    case 'unknown':
      return 'var(--status-offline)'
    case 'error':
    case 'failed':
    case 'unhealthy':
      return 'var(--status-error)'
    case 'warning':
    case 'degraded':
      return 'var(--status-warning)'
    default:
      return 'var(--status-processing)'
  }
}
