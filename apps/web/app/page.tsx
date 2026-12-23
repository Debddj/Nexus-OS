'use client'

import { useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import { motion, AnimatePresence } from 'framer-motion'
import { useAuth } from '@/hooks'

export default function BootScreen() {
  const router = useRouter()
  const { checkSession } = useAuth()
  const [booted, setBooted] = useState(false)
  const [targetRoute, setTargetRoute] = useState<'/home' | '/login' | null>(null)

  useEffect(() => {
    let cancelled = false
    checkSession().then((ok) => {
      if (!cancelled) {
        setTargetRoute(ok ? '/home' : '/login')
      }
    })
    const timer = setTimeout(() => setBooted(true), 1600)
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [checkSession])

  useEffect(() => {
    if (booted && targetRoute) {
      router.replace(targetRoute)
    }
  }, [booted, targetRoute, router])

  return (
    <div className="fixed inset-0 flex items-center justify-center"
         style={{ background: 'var(--bg-void)' }}>
      <AnimatePresence>
        {!booted && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0, scale: 0.95 }}
            transition={{ duration: 0.6 }}
            className="flex flex-col items-center gap-8"
          >
            {/* Nexus Logo / Brain Icon */}
            <motion.div
              className="relative w-24 h-24"
              initial={{ scale: 0.5, opacity: 0 }}
              animate={{ scale: 1, opacity: 1 }}
              transition={{ delay: 0.2, duration: 0.8, ease: [0.16, 1, 0.3, 1] }}
            >
              <div className="absolute inset-0 rounded-full"
                   style={{
                     background: 'radial-gradient(circle, rgba(99,102,241,0.3) 0%, transparent 70%)',
                     filter: 'blur(20px)',
                   }} />
              <svg viewBox="0 0 96 96" fill="none" className="relative z-10 w-full h-full">
                <circle cx="48" cy="48" r="36" stroke="url(#nexus-grad)" strokeWidth="1.5" opacity="0.6" />
                <circle cx="48" cy="48" r="24" stroke="url(#nexus-grad)" strokeWidth="1" opacity="0.4" />
                {/* Neural nodes */}
                <motion.circle cx="48" cy="24" r="3" fill="#6366f1"
                  animate={{ opacity: [0.4, 1, 0.4] }}
                  transition={{ duration: 2, repeat: Infinity, delay: 0 }} />
                <motion.circle cx="72" cy="40" r="3" fill="#22d3ee"
                  animate={{ opacity: [0.4, 1, 0.4] }}
                  transition={{ duration: 2, repeat: Infinity, delay: 0.3 }} />
                <motion.circle cx="64" cy="68" r="3" fill="#a78bfa"
                  animate={{ opacity: [0.4, 1, 0.4] }}
                  transition={{ duration: 2, repeat: Infinity, delay: 0.6 }} />
                <motion.circle cx="32" cy="68" r="3" fill="#34d399"
                  animate={{ opacity: [0.4, 1, 0.4] }}
                  transition={{ duration: 2, repeat: Infinity, delay: 0.9 }} />
                <motion.circle cx="24" cy="40" r="3" fill="#fbbf24"
                  animate={{ opacity: [0.4, 1, 0.4] }}
                  transition={{ duration: 2, repeat: Infinity, delay: 1.2 }} />
                {/* Core */}
                <motion.circle cx="48" cy="48" r="6" fill="#6366f1"
                  animate={{ r: [5, 7, 5], opacity: [0.6, 1, 0.6] }}
                  transition={{ duration: 2, repeat: Infinity }} />
                {/* Connections */}
                <line x1="48" y1="24" x2="48" y2="42" stroke="#6366f1" strokeWidth="0.5" opacity="0.3" />
                <line x1="72" y1="40" x2="54" y2="46" stroke="#22d3ee" strokeWidth="0.5" opacity="0.3" />
                <line x1="64" y1="68" x2="52" y2="52" stroke="#a78bfa" strokeWidth="0.5" opacity="0.3" />
                <line x1="32" y1="68" x2="44" y2="52" stroke="#34d399" strokeWidth="0.5" opacity="0.3" />
                <line x1="24" y1="40" x2="42" y2="46" stroke="#fbbf24" strokeWidth="0.5" opacity="0.3" />
                <defs>
                  <linearGradient id="nexus-grad" x1="12" y1="12" x2="84" y2="84">
                    <stop stopColor="#6366f1" />
                    <stop offset="0.5" stopColor="#22d3ee" />
                    <stop offset="1" stopColor="#a78bfa" />
                  </linearGradient>
                </defs>
              </svg>
            </motion.div>

            {/* Title */}
            <motion.div
              className="text-center"
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: 0.6, duration: 0.6 }}
            >
              <h1 className="text-2xl font-bold tracking-tight"
                  style={{ color: 'var(--text-primary)' }}>
                NEXUS <span className="font-light" style={{ color: 'var(--accent-indigo-light)' }}>OS</span>
              </h1>
              <p className="mt-2 text-xs tracking-[0.2em] uppercase"
                 style={{ color: 'var(--text-muted)' }}>
                Personal Agentic Operating System
              </p>
            </motion.div>

            {/* Loading bar */}
            <motion.div
              className="w-48 h-0.5 rounded-full overflow-hidden"
              style={{ background: 'var(--border-default)' }}
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              transition={{ delay: 1 }}
            >
              <motion.div
                className="h-full rounded-full"
                style={{
                  background: 'linear-gradient(90deg, #6366f1, #22d3ee, #a78bfa)',
                }}
                initial={{ width: '0%' }}
                animate={{ width: '100%' }}
                transition={{ delay: 1, duration: 1.2, ease: [0.16, 1, 0.3, 1] }}
              />
            </motion.div>

            {/* Status text */}
            <motion.p
              className="text-xs"
              style={{ color: 'var(--text-ghost)', fontFamily: 'var(--font-mono)' }}
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              transition={{ delay: 1.2 }}
            >
              Initializing neural pathways...
            </motion.p>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}
