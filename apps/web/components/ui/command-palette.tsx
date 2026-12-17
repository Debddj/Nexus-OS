'use client'

import { useAppStore } from '@/stores'
import { motion, AnimatePresence } from 'framer-motion'
import { Command } from 'cmdk'
import { useRouter } from 'next/navigation'
import {
  Brain, MessageSquare, Cpu, Users, Database, GitBranch,
  FolderKanban, Code2, Terminal, Workflow, Plug, FileText,
  Search, BarChart3, Settings, Plus, Zap,
} from 'lucide-react'

const commands = [
  { id: 'home', label: 'Go to Brain', icon: Brain, href: '/home', group: 'Navigation' },
  { id: 'chat', label: 'Open Chat', icon: MessageSquare, href: '/chat', group: 'Navigation' },
  { id: 'models', label: 'Model Hub', icon: Cpu, href: '/models', group: 'Navigation' },
  { id: 'agents', label: 'Agent Pool', icon: Users, href: '/agents', group: 'Navigation' },
  { id: 'memory', label: 'Memory Explorer', icon: Database, href: '/memory', group: 'Navigation' },
  { id: 'knowledge', label: 'Knowledge Graph', icon: GitBranch, href: '/knowledge', group: 'Navigation' },
  { id: 'projects', label: 'Projects', icon: FolderKanban, href: '/projects', group: 'Navigation' },
  { id: 'editor', label: 'Code Editor', icon: Code2, href: '/editor', group: 'Navigation' },
  { id: 'terminal', label: 'Terminal', icon: Terminal, href: '/terminal', group: 'Navigation' },
  { id: 'automations', label: 'Automations', icon: Workflow, href: '/automations', group: 'Navigation' },
  { id: 'mcp', label: 'MCP Servers', icon: Plug, href: '/mcp', group: 'Navigation' },
  { id: 'notes', label: 'Notes', icon: FileText, href: '/notes', group: 'Navigation' },
  { id: 'search', label: 'Global Search', icon: Search, href: '/search', group: 'Navigation' },
  { id: 'dashboards', label: 'Dashboards', icon: BarChart3, href: '/dashboards', group: 'Navigation' },
  { id: 'settings', label: 'Settings', icon: Settings, href: '/settings', group: 'Navigation' },
  { id: 'new-chat', label: 'New Conversation', icon: Plus, action: 'new-chat', group: 'Actions' },
  { id: 'new-note', label: 'New Note', icon: Plus, action: 'new-note', group: 'Actions' },
  { id: 'quick-action', label: 'Quick Agent Task', icon: Zap, action: 'quick-task', group: 'Actions' },
]

export function CommandPalette() {
  const { isCommandPaletteOpen, setCommandPaletteOpen } = useAppStore()
  const router = useRouter()

  const handleSelect = (command: typeof commands[number]) => {
    setCommandPaletteOpen(false)
    if (command.href) {
      router.push(command.href)
      return
    }
    if (command.action === 'new-chat') {
      router.push('/chat')
    } else if (command.action === 'new-note') {
      router.push('/notes')
    } else if (command.action === 'quick-task') {
      router.push('/agents')
    }
  }

  return (
    <AnimatePresence>
      {isCommandPaletteOpen && (
        <>
          {/* Backdrop */}
          <motion.div
            className="fixed inset-0"
            style={{ background: 'var(--bg-overlay)', zIndex: 100 }}
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={() => setCommandPaletteOpen(false)}
          />

          {/* Palette */}
          <motion.div
            className="fixed left-1/2 glass-panel-elevated overflow-hidden"
            style={{
              top: '20%',
              width: '560px',
              maxHeight: '440px',
              zIndex: 101,
            }}
            initial={{ opacity: 0, y: -10, x: '-50%', scale: 0.98 }}
            animate={{ opacity: 1, y: 0, x: '-50%', scale: 1 }}
            exit={{ opacity: 0, y: -10, x: '-50%', scale: 0.98 }}
            transition={{ duration: 0.15, ease: [0.16, 1, 0.3, 1] }}
          >
            <Command className="flex flex-col" label="Command palette">
              {/* Search input */}
              <div
                className="flex items-center gap-2 px-4 h-12"
                style={{ borderBottom: '1px solid var(--border-default)' }}
              >
                <Search size={16} style={{ color: 'var(--text-muted)', flexShrink: 0 }} />
                <Command.Input
                  placeholder="Type a command or search..."
                  className="flex-1 bg-transparent border-none outline-none text-sm"
                  style={{
                    color: 'var(--text-primary)',
                    fontFamily: 'var(--font-sans)',
                  }}
                  autoFocus
                />
              </div>

              {/* Results */}
              <Command.List
                className="overflow-y-auto p-2"
                style={{ maxHeight: '380px' }}
              >
                <Command.Empty className="py-6 text-center text-sm" style={{ color: 'var(--text-muted)' }}>
                  No results found.
                </Command.Empty>

                {['Navigation', 'Actions'].map((group) => (
                  <Command.Group
                    key={group}
                    heading={group}
                    className="mb-2"
                  >
                    <div className="px-2 py-1 text-[10px] font-medium tracking-wider uppercase"
                         style={{ color: 'var(--text-ghost)' }}>
                      {group}
                    </div>
                    {commands
                      .filter((c) => c.group === group)
                      .map((cmd) => {
                        const Icon = cmd.icon
                        return (
                          <Command.Item
                            key={cmd.id}
                            value={cmd.label}
                            onSelect={() => handleSelect(cmd)}
                            className="flex items-center gap-3 px-3 py-2 rounded-lg cursor-pointer
                                     transition-colors text-sm"
                            style={{
                              color: 'var(--text-secondary)',
                            }}
                            data-selected-style={{
                              background: 'var(--bg-active)',
                              color: 'var(--text-primary)',
                            }}
                          >
                            <Icon size={16} />
                            <span>{cmd.label}</span>
                          </Command.Item>
                        )
                      })}
                  </Command.Group>
                ))}
              </Command.List>
            </Command>
          </motion.div>
        </>
      )}
    </AnimatePresence>
  )
}
