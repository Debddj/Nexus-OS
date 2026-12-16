'use client'

import { Dock } from '@/components/ui/dock'
import { TopBar } from '@/components/ui/topbar'
import { BottomBar } from '@/components/ui/bottombar'
import { CommandPalette } from '@/components/ui/command-palette'
import { NotificationCenter } from '@/components/notifications/notification-center'
import { useAppStore } from '@/stores'
import { useEffect } from 'react'

export default function DashboardLayout({
  children,
}: {
  children: React.ReactNode
}) {
  const { isCommandPaletteOpen, setCommandPaletteOpen } = useAppStore()

  // Global keyboard shortcuts
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      // Cmd+K or Ctrl+K — Command Palette
      if ((e.metaKey || e.ctrlKey) && e.key === 'k') {
        e.preventDefault()
        setCommandPaletteOpen(!isCommandPaletteOpen)
      }
      // Escape — close palette
      if (e.key === 'Escape' && isCommandPaletteOpen) {
        setCommandPaletteOpen(false)
      }
    }

    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [isCommandPaletteOpen, setCommandPaletteOpen])

  return (
    <div className="nexus-os">
      <Dock />
      <TopBar />
      <main className="nexus-main" style={{ padding: '12px' }}>
        {children}
      </main>
      <BottomBar />
      <CommandPalette />
      <NotificationCenter />
    </div>
  )
}
