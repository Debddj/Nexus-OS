'use client'

import { usePathname } from 'next/navigation'
import Link from 'next/link'
import { motion } from 'framer-motion'
import {
  Brain,
  MessageSquare,
  Cpu,
  Users,
  Database,
  GitBranch,
  FolderKanban,
  Code2,
  Terminal,
  Workflow,
  Plug,
  FileText,
  Search,
  BarChart3,
  Settings,
} from 'lucide-react'
import type { DockItem } from '@/types'

const dockItems: DockItem[] = [
  { id: 'home', label: 'Brain', icon: 'Brain', href: '/home' },
  { id: 'chat', label: 'Chat', icon: 'MessageSquare', href: '/chat' },
  { id: 'models', label: 'Models', icon: 'Cpu', href: '/models' },
  { id: 'agents', label: 'Agents', icon: 'Users', href: '/agents' },
  { id: 'memory', label: 'Memory', icon: 'Database', href: '/memory' },
  { id: 'knowledge', label: 'Knowledge', icon: 'GitBranch', href: '/knowledge' },
  { id: 'projects', label: 'Projects', icon: 'FolderKanban', href: '/projects' },
  { id: 'editor', label: 'Editor', icon: 'Code2', href: '/editor' },
  { id: 'terminal', label: 'Terminal', icon: 'Terminal', href: '/terminal' },
  { id: 'automations', label: 'Automations', icon: 'Workflow', href: '/automations' },
  { id: 'mcp', label: 'MCP', icon: 'Plug', href: '/mcp' },
  { id: 'notes', label: 'Notes', icon: 'FileText', href: '/notes' },
  { id: 'search', label: 'Search', icon: 'Search', href: '/search' },
  { id: 'dashboards', label: 'Dashboards', icon: 'BarChart3', href: '/dashboards' },
  { id: 'settings', label: 'Settings', icon: 'Settings', href: '/settings' },
]

const iconMap: Record<string, React.ComponentType<{ size?: number; className?: string }>> = {
  Brain, MessageSquare, Cpu, Users, Database, GitBranch,
  FolderKanban, Code2, Terminal, Workflow, Plug, FileText,
  Search, BarChart3, Settings,
}

export function Dock() {
  const pathname = usePathname()

  return (
    <nav
      className="nexus-dock flex flex-col items-center py-3 gap-1 glass"
      style={{
        borderRight: '1px solid var(--border-subtle)',
        zIndex: 50,
      }}
    >
      {/* Nexus Logo */}
      <Link href="/home" className="mb-3 flex items-center justify-center w-10 h-10">
        <div
          className="w-8 h-8 rounded-lg flex items-center justify-center"
          style={{
            background: 'linear-gradient(135deg, rgba(99,102,241,0.2), rgba(34,211,238,0.15))',
            border: '1px solid rgba(99,102,241,0.3)',
          }}
        >
          <span className="text-sm font-bold" style={{ color: 'var(--accent-indigo-light)' }}>N</span>
        </div>
      </Link>

      <div className="w-8 h-px mb-2" style={{ background: 'var(--border-default)' }} />

      {/* Dock Items */}
      <div className="flex-1 flex flex-col gap-0.5 overflow-y-auto overflow-x-hidden"
           style={{ scrollbarWidth: 'none' }}>
        {dockItems.map((item) => {
          const Icon = iconMap[item.icon]
          const isActive = pathname === item.href

          return (
            <Link key={item.id} href={item.href} title={item.label}>
              <motion.div
                className="relative w-10 h-10 flex items-center justify-center rounded-xl cursor-pointer group"
                style={{
                  background: isActive ? 'var(--bg-active)' : 'transparent',
                  color: isActive ? 'var(--accent-indigo-light)' : 'var(--text-muted)',
                }}
                whileHover={{ scale: 1.1, background: 'var(--bg-hover)' }}
                whileTap={{ scale: 0.95 }}
                transition={{ type: 'spring', stiffness: 400, damping: 25 }}
              >
                {Icon && <Icon size={18} />}

                {/* Active indicator */}
                {isActive && (
                  <motion.div
                    layoutId="dock-indicator"
                    className="absolute left-0 w-0.5 h-5 rounded-r-full"
                    style={{ background: 'var(--accent-indigo)' }}
                    transition={{ type: 'spring', stiffness: 400, damping: 30 }}
                  />
                )}

                {/* Tooltip */}
                <div
                  className="absolute left-14 px-2.5 py-1 rounded-md text-xs font-medium whitespace-nowrap
                             opacity-0 group-hover:opacity-100 pointer-events-none transition-opacity"
                  style={{
                    background: 'var(--bg-elevated)',
                    color: 'var(--text-primary)',
                    border: '1px solid var(--border-strong)',
                    boxShadow: 'var(--shadow-md)',
                    transitionDuration: 'var(--duration-fast)',
                    zIndex: 100,
                  }}
                >
                  {item.label}
                </div>

                {/* Badge */}
                {item.badge && item.badge > 0 && (
                  <span
                    className="absolute -top-0.5 -right-0.5 w-4 h-4 rounded-full text-[10px] font-bold
                               flex items-center justify-center"
                    style={{
                      background: 'var(--accent-rose)',
                      color: '#fff',
                    }}
                  >
                    {item.badge > 9 ? '9+' : item.badge}
                  </span>
                )}
              </motion.div>
            </Link>
          )
        })}
      </div>
    </nav>
  )
}
