'use client'

import { useCallback, useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import { motion } from 'framer-motion'
import {
  Bell,
  Check,
  Cpu,
  Database,
  Globe,
  Key,
  LogOut,
  Palette,
  Save,
  Settings,
  Shield,
  User,
} from 'lucide-react'
import { api, isApiError } from '@/services/api'
import { useAuth } from '@/hooks'
import { useModelStore } from '@/stores'
import { ErrorBanner, LoadingState } from '@/components/ui/async-state'
import { MemorySettingsPanel } from '@/components/memory/memory-settings-panel'
import type { SystemSettings } from '@/types'

const settingsSections = [
  { id: 'general', label: 'General', icon: Settings },
  { id: 'models', label: 'API Keys', icon: Key },
  { id: 'appearance', label: 'Appearance', icon: Palette },
  { id: 'notifications', label: 'Notifications', icon: Bell },
  { id: 'security', label: 'Security', icon: Shield },
  { id: 'memory', label: 'Memory', icon: Database },
  { id: 'performance', label: 'Performance', icon: Cpu },
  { id: 'integrations', label: 'Integrations', icon: Globe },
  { id: 'profile', label: 'Profile', icon: User },
]

export default function SettingsPage() {
  const router = useRouter()
  const { user, logout } = useAuth()
  const { models, setModels } = useModelStore()

  const [activeSection, setActiveSection] = useState('general')
  const [settings, setSettings] = useState<SystemSettings>({
    defaultModelId: 'claude-sonnet-4',
    temperature: 0.7,
    maxTokens: 4096,
    streamResponses: true,
    notificationsEnabled: true,
  })
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [savedNotice, setSavedNotice] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const loadSettings = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const [settingsRes, modelsRes] = await Promise.allSettled([
        api.settings.get(),
        api.models.list(),
      ])
      if (settingsRes.status === 'fulfilled') {
        setSettings(settingsRes.value)
      } else {
        setError(
          isApiError(settingsRes.reason)
            ? settingsRes.reason.detail
            : 'Failed to load settings'
        )
      }
      if (modelsRes.status === 'fulfilled') {
        setModels(modelsRes.value)
      }
    } finally {
      setLoading(false)
    }
  }, [setModels])

  useEffect(() => {
    void loadSettings()
  }, [loadSettings])

  const handleSave = async () => {
    setSaving(true)
    setError(null)
    setSavedNotice(false)
    try {
      const updated = await api.settings.update(settings)
      setSettings(updated)
      setSavedNotice(true)
      setTimeout(() => setSavedNotice(false), 2500)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to save settings')
    } finally {
      setSaving(false)
    }
  }

  const handleLogout = async () => {
    await logout()
    router.replace('/login')
  }

  return (
    <div className="h-full flex gap-3">
      {/* Sidebar */}
      <div
        className="w-56 glass-panel p-2"
        style={{ borderRadius: 'var(--radius-lg) 0 0 var(--radius-lg)' }}
      >
        <div className="px-3 py-2 mb-2">
          <h2 className="text-subheading" style={{ color: 'var(--text-primary)' }}>
            Settings
          </h2>
        </div>
        {settingsSections.map((section) => {
          const Icon = section.icon
          return (
            <button
              key={section.id}
              onClick={() => setActiveSection(section.id)}
              className="w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-xs transition-colors mb-0.5"
              style={{
                background: activeSection === section.id ? 'var(--bg-active)' : 'transparent',
                color: activeSection === section.id ? 'var(--text-primary)' : 'var(--text-muted)',
                border: 'none',
                cursor: 'pointer',
                textAlign: 'left',
              }}
            >
              <Icon size={14} />
              {section.label}
            </button>
          )
        })}
      </div>

      {/* Content */}
      <div
        className="flex-1 glass-panel p-6 overflow-y-auto"
        style={{ borderRadius: '0 var(--radius-lg) var(--radius-lg) 0' }}
      >
        {error && (
          <div className="mb-4">
            <ErrorBanner message={error} onRetry={() => void loadSettings()} />
          </div>
        )}

        {loading ? (
          <LoadingState label="Loading settings..." />
        ) : (
          <motion.div
            key={activeSection}
            initial={{ opacity: 0, y: 5 }}
            animate={{ opacity: 1, y: 0 }}
          >
            {activeSection === 'general' && (
              <div className="space-y-6">
                <h3 className="text-heading" style={{ color: 'var(--text-primary)' }}>
                  General Settings
                </h3>

                <div className="space-y-4">
                  <div>
                    <label
                      className="text-xs font-medium block mb-1.5"
                      style={{ color: 'var(--text-secondary)' }}
                    >
                      Default Model
                    </label>
                    <select
                      value={settings.defaultModelId}
                      onChange={(e) =>
                        setSettings((prev) => ({ ...prev, defaultModelId: e.target.value }))
                      }
                      className="w-full max-w-sm px-3 py-2 rounded-lg text-xs"
                      style={{
                        background: 'var(--bg-hover)',
                        border: '1px solid var(--border-default)',
                        color: 'var(--text-primary)',
                      }}
                    >
                      {models.length > 0 ? (
                        models.map((m) => (
                          <option key={m.id} value={m.id}>
                            {m.displayName}
                          </option>
                        ))
                      ) : (
                        <option value={settings.defaultModelId}>{settings.defaultModelId}</option>
                      )}
                    </select>
                  </div>

                  <div>
                    <label
                      className="text-xs font-medium block mb-1.5"
                      style={{ color: 'var(--text-secondary)' }}
                    >
                      Temperature ({settings.temperature.toFixed(2)})
                    </label>
                    <input
                      type="range"
                      min="0"
                      max="100"
                      value={Math.round(settings.temperature * 100)}
                      onChange={(e) =>
                        setSettings((prev) => ({
                          ...prev,
                          temperature: Number(e.target.value) / 100,
                        }))
                      }
                      className="w-full max-w-sm"
                    />
                  </div>
                </div>

                <div className="flex items-center gap-3">
                  <button
                    onClick={() => void handleSave()}
                    disabled={saving}
                    className="flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-medium"
                    style={{
                      background: 'var(--accent-indigo)',
                      color: '#fff',
                      border: 'none',
                      cursor: saving ? 'wait' : 'pointer',
                    }}
                  >
                    <Save size={12} />
                    {saving ? 'Saving...' : 'Save Changes'}
                  </button>
                  {savedNotice && (
                    <span className="flex items-center gap-1 text-xs" style={{ color: 'var(--accent-emerald)' }}>
                      <Check size={12} /> Saved
                    </span>
                  )}
                </div>
              </div>
            )}

            {(activeSection === 'profile' || activeSection === 'security') && (
              <div className="space-y-6">
                <h3 className="text-heading" style={{ color: 'var(--text-primary)' }}>
                  {activeSection === 'profile' ? 'User Profile' : 'Session & Security'}
                </h3>

                <div className="glass-panel p-4 max-w-md space-y-3">
                  <div>
                    <p className="text-[10px] uppercase tracking-wider" style={{ color: 'var(--text-ghost)' }}>
                      Authenticated User
                    </p>
                    <p className="text-sm font-medium mt-0.5" style={{ color: 'var(--text-primary)' }}>
                      {user?.displayName || user?.email || 'Admin'}
                    </p>
                  </div>
                  <div>
                    <p className="text-[10px] uppercase tracking-wider" style={{ color: 'var(--text-ghost)' }}>
                      Email
                    </p>
                    <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
                      {user?.email || '—'}
                    </p>
                  </div>
                  <div>
                    <p className="text-[10px] uppercase tracking-wider" style={{ color: 'var(--text-ghost)' }}>
                      Role
                    </p>
                    <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)', fontFamily: 'var(--font-mono)' }}>
                      {user?.role || 'admin'}
                    </p>
                  </div>
                </div>

                <button
                  onClick={() => void handleLogout()}
                  className="flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-medium"
                  style={{
                    background: 'var(--accent-rose-glow)',
                    border: '1px solid rgba(251, 113, 133, 0.3)',
                    color: 'var(--accent-rose)',
                    cursor: 'pointer',
                  }}
                >
                  <LogOut size={14} /> Sign Out of Nexus OS
                </button>
              </div>
            )}

            {activeSection === 'memory' && (
              <div className="space-y-6">
                <div>
                  <h3 className="text-heading" style={{ color: 'var(--text-primary)' }}>
                    Personalised Memory
                  </h3>
                  <p className="text-xs mt-1" style={{ color: 'var(--text-muted)' }}>
                    Control how Nexus captures, evaluates, and consolidates memories across
                    conversations, projects, and verified workflows.
                  </p>
                </div>
                <MemorySettingsPanel />
              </div>
            )}

            {!['general', 'profile', 'security', 'memory'].includes(activeSection) && (
              <div className="space-y-4">
                <h3 className="text-heading" style={{ color: 'var(--text-primary)' }}>
                  {settingsSections.find((s) => s.id === activeSection)?.label}
                </h3>
                <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
                  Current configuration values synced from backend:
                </p>
                <pre
                  className="glass-panel p-4 text-xs overflow-auto"
                  style={{ color: 'var(--text-secondary)', fontFamily: 'var(--font-mono)' }}
                >
                  {JSON.stringify(settings, null, 2)}
                </pre>
              </div>
            )}
          </motion.div>
        )}
      </div>
    </div>
  )
}
