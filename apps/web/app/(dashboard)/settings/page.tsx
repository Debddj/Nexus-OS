'use client'

import { motion } from 'framer-motion'
import { Settings, Key, Palette, Bell, Shield, Database, Cpu, Globe, User, Save } from 'lucide-react'
import { useState } from 'react'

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
  const [activeSection, setActiveSection] = useState('general')

  return (
    <div className="h-full flex gap-3">
      {/* Sidebar */}
      <div className="w-56 glass-panel p-2"
           style={{ borderRadius: 'var(--radius-lg) 0 0 var(--radius-lg)' }}>
        <div className="px-3 py-2 mb-2">
          <h2 className="text-subheading" style={{ color: 'var(--text-primary)' }}>Settings</h2>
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
                border: 'none', cursor: 'pointer', textAlign: 'left',
              }}
            >
              <Icon size={14} />
              {section.label}
            </button>
          )
        })}
      </div>

      {/* Content */}
      <div className="flex-1 glass-panel p-6 overflow-y-auto"
           style={{ borderRadius: '0 var(--radius-lg) var(--radius-lg) 0' }}>
        <motion.div
          key={activeSection}
          initial={{ opacity: 0, y: 5 }}
          animate={{ opacity: 1, y: 0 }}
        >
          {activeSection === 'general' && (
            <div className="space-y-6">
              <h3 className="text-heading" style={{ color: 'var(--text-primary)' }}>General Settings</h3>

              <div className="space-y-4">
                <div>
                  <label className="text-xs font-medium block mb-1.5" style={{ color: 'var(--text-secondary)' }}>
                    Default Model
                  </label>
                  <select className="w-full max-w-sm px-3 py-2 rounded-lg text-xs"
                          style={{
                            background: 'var(--bg-hover)',
                            border: '1px solid var(--border-default)',
                            color: 'var(--text-primary)',
                          }}>
                    <option>Claude Sonnet 4</option>
                    <option>GPT-4o</option>
                    <option>Claude Opus 4</option>
                    <option>o3</option>
                  </select>
                </div>

                <div>
                  <label className="text-xs font-medium block mb-1.5" style={{ color: 'var(--text-secondary)' }}>
                    Default Workspace
                  </label>
                  <select className="w-full max-w-sm px-3 py-2 rounded-lg text-xs"
                          style={{
                            background: 'var(--bg-hover)',
                            border: '1px solid var(--border-default)',
                            color: 'var(--text-primary)',
                          }}>
                    <option>Software Engineering</option>
                    <option>Research</option>
                    <option>Personal</option>
                  </select>
                </div>

                <div>
                  <label className="text-xs font-medium block mb-1.5" style={{ color: 'var(--text-secondary)' }}>
                    Temperature
                  </label>
                  <input type="range" min="0" max="100" defaultValue="70"
                         className="w-full max-w-sm" />
                  <span className="text-[10px] ml-2" style={{ color: 'var(--text-ghost)' }}>0.7</span>
                </div>
              </div>

              <button className="flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-medium"
                      style={{ background: 'var(--accent-indigo)', color: '#fff', border: 'none', cursor: 'pointer' }}>
                <Save size={12} /> Save Changes
              </button>
            </div>
          )}

          {activeSection === 'models' && (
            <div className="space-y-6">
              <h3 className="text-heading" style={{ color: 'var(--text-primary)' }}>API Keys</h3>
              <p className="text-xs" style={{ color: 'var(--text-muted)' }}>
                Configure your AI provider API keys. Keys are encrypted and stored securely.
              </p>
              {[
                { name: 'OpenAI', env: 'OPENAI_API_KEY', placeholder: 'sk-...' },
                { name: 'Anthropic', env: 'ANTHROPIC_API_KEY', placeholder: 'sk-ant-...' },
                { name: 'Ollama', env: 'OLLAMA_HOST', placeholder: 'http://localhost:11434' },
              ].map((key) => (
                <div key={key.name}>
                  <label className="text-xs font-medium block mb-1.5" style={{ color: 'var(--text-secondary)' }}>
                    {key.name} <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>({key.env})</span>
                  </label>
                  <input
                    type="password"
                    placeholder={key.placeholder}
                    className="w-full max-w-md px-3 py-2 rounded-lg text-xs"
                    style={{
                      background: 'var(--bg-hover)',
                      border: '1px solid var(--border-default)',
                      color: 'var(--text-primary)',
                      fontFamily: 'var(--font-mono)',
                    }}
                  />
                </div>
              ))}
            </div>
          )}

          {!['general', 'models'].includes(activeSection) && (
            <div className="flex flex-col items-center justify-center h-64 gap-3">
              <Settings size={32} style={{ color: 'var(--text-ghost)' }} />
              <p className="text-sm" style={{ color: 'var(--text-muted)' }}>
                {settingsSections.find((s) => s.id === activeSection)?.label} settings
              </p>
              <p className="text-xs" style={{ color: 'var(--text-ghost)' }}>
                Configuration options will be added as features are built
              </p>
            </div>
          )}
        </motion.div>
      </div>
    </div>
  )
}
