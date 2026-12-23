'use client'

import { useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import { motion } from 'framer-motion'
import { AlertCircle, ArrowRight, Eye, EyeOff, Loader2, Lock, Mail, ShieldCheck } from 'lucide-react'
import { useAuth } from '@/hooks'

export default function LoginPage() {
  const router = useRouter()
  const {
    isAuthenticated,
    isCheckingSession,
    hasCheckedSession,
    authError,
    checkSession,
    login,
    clearError,
  } = useAuth()

  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [localError, setLocalError] = useState<string | null>(null)

  useEffect(() => {
    if (!hasCheckedSession) {
      void checkSession()
    }
  }, [hasCheckedSession, checkSession])

  useEffect(() => {
    if (isAuthenticated) {
      router.replace('/home')
    }
  }, [isAuthenticated, router])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setLocalError(null)
    clearError()

    const trimmedEmail = email.trim()
    if (!trimmedEmail || !password) {
      setLocalError('Please enter both your email and password.')
      return
    }

    setSubmitting(true)
    try {
      await login(trimmedEmail, password)
      router.replace('/home')
    } catch {
      // authError in store already captures structured API error
    } finally {
      setSubmitting(false)
    }
  }

  const displayError = localError || authError

  return (
    <div
      className="min-h-screen w-screen flex items-center justify-center p-4 relative overflow-hidden"
      style={{ background: 'var(--bg-void)' }}
    >
      {/* Subtle ambient glows */}
      <div
        className="pointer-events-none absolute -top-32 left-1/2 -translate-x-1/2 w-[560px] h-[360px] rounded-full opacity-30"
        style={{
          background: 'radial-gradient(circle, rgba(99,102,241,0.35) 0%, transparent 70%)',
          filter: 'blur(60px)',
        }}
      />
      <div
        className="pointer-events-none absolute -bottom-32 right-1/4 w-[420px] h-[280px] rounded-full opacity-20"
        style={{
          background: 'radial-gradient(circle, rgba(34,211,238,0.3) 0%, transparent 70%)',
          filter: 'blur(60px)',
        }}
      />

      <motion.div
        initial={{ opacity: 0, y: 14, scale: 0.98 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        transition={{ duration: 0.4, ease: [0.16, 1, 0.3, 1] }}
        className="w-full max-w-md glass-panel-elevated p-8 relative z-10"
      >
        {/* Brand Header */}
        <div className="flex flex-col items-center text-center mb-7">
          <div
            className="w-12 h-12 rounded-2xl flex items-center justify-center mb-4"
            style={{
              background: 'linear-gradient(135deg, rgba(99,102,241,0.22), rgba(34,211,238,0.16))',
              border: '1px solid rgba(99,102,241,0.35)',
              boxShadow: 'var(--shadow-glow-indigo)',
            }}
          >
            <ShieldCheck size={22} style={{ color: 'var(--accent-indigo-light)' }} />
          </div>
          <h1 className="text-heading tracking-tight" style={{ color: 'var(--text-primary)' }}>
            NEXUS <span className="font-light" style={{ color: 'var(--accent-indigo-light)' }}>OS</span>
          </h1>
          <p className="text-caption mt-1">
            Sign in to access your personal agentic workspace
          </p>
        </div>

        {/* Error Alert */}
        {displayError && (
          <motion.div
            initial={{ opacity: 0, y: -4 }}
            animate={{ opacity: 1, y: 0 }}
            role="alert"
            className="flex items-start gap-2.5 p-3 rounded-lg mb-5 text-xs"
            style={{
              background: 'var(--accent-rose-glow)',
              border: '1px solid rgba(251,113,133,0.3)',
              color: 'var(--accent-rose)',
            }}
          >
            <AlertCircle size={15} className="flex-shrink-0 mt-0.5" />
            <span>{displayError}</span>
          </motion.div>
        )}

        {/* Login Form */}
        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label
              htmlFor="login-email"
              className="block text-xs font-medium mb-1.5"
              style={{ color: 'var(--text-secondary)' }}
            >
              Email Address
            </label>
            <div
              className="flex items-center gap-2.5 px-3 py-2.5 rounded-lg transition-colors"
              style={{
                background: 'var(--bg-hover)',
                border: '1px solid var(--border-default)',
              }}
            >
              <Mail size={15} style={{ color: 'var(--text-muted)' }} />
              <input
                id="login-email"
                type="email"
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="admin@nexus.local"
                disabled={submitting}
                className="flex-1 bg-transparent border-none outline-none text-sm"
                style={{ color: 'var(--text-primary)' }}
                required
              />
            </div>
          </div>

          <div>
            <label
              htmlFor="login-password"
              className="block text-xs font-medium mb-1.5"
              style={{ color: 'var(--text-secondary)' }}
            >
              Password
            </label>
            <div
              className="flex items-center gap-2.5 px-3 py-2.5 rounded-lg transition-colors"
              style={{
                background: 'var(--bg-hover)',
                border: '1px solid var(--border-default)',
              }}
            >
              <Lock size={15} style={{ color: 'var(--text-muted)' }} />
              <input
                id="login-password"
                type={showPassword ? 'text' : 'password'}
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter your password"
                disabled={submitting}
                className="flex-1 bg-transparent border-none outline-none text-sm"
                style={{ color: 'var(--text-primary)' }}
                required
              />
              <button
                type="button"
                onClick={() => setShowPassword((prev) => !prev)}
                aria-label={showPassword ? 'Hide password' : 'Show password'}
                className="p-0.5 rounded transition-colors"
                style={{
                  background: 'transparent',
                  border: 'none',
                  color: 'var(--text-muted)',
                  cursor: 'pointer',
                }}
              >
                {showPassword ? <EyeOff size={15} /> : <Eye size={15} />}
              </button>
            </div>
          </div>

          <button
            type="submit"
            disabled={submitting || isCheckingSession}
            className="w-full flex items-center justify-center gap-2 py-2.5 px-4 rounded-lg text-sm font-medium transition-all mt-2"
            style={{
              background: 'var(--accent-indigo)',
              color: '#fff',
              border: 'none',
              cursor: submitting ? 'not-allowed' : 'pointer',
              opacity: submitting ? 0.7 : 1,
              boxShadow: 'var(--shadow-glow-indigo)',
            }}
          >
            {submitting ? (
              <>
                <Loader2 size={16} className="animate-spin" />
                Signing in...
              </>
            ) : (
              <>
                Sign In
                <ArrowRight size={16} />
              </>
            )}
          </button>
        </form>

        <div
          className="mt-6 pt-4 text-center text-[11px]"
          style={{
            borderTop: '1px solid var(--border-subtle)',
            color: 'var(--text-ghost)',
            fontFamily: 'var(--font-mono)',
          }}
        >
          HTTP-only cookie session · Argon2id protected
        </div>
      </motion.div>
    </div>
  )
}
