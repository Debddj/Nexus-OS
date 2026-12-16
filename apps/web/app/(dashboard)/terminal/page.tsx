'use client'

import { useEffect, useRef, useState } from 'react'
import { motion } from 'framer-motion'
import { Terminal as TerminalIcon, Plus, X, Maximize2, Minimize2 } from 'lucide-react'
import { cn } from '@/lib/utils'

export default function TerminalPage() {
  const terminalRef = useRef<HTMLDivElement>(null)
  const [tabs, setTabs] = useState([
    { id: '1', title: 'Terminal 1', isActive: true },
  ])
  const [lines, setLines] = useState<{ type: 'input' | 'output' | 'error'; content: string }[]>([
    { type: 'output', content: '╔══════════════════════════════════════════════╗' },
    { type: 'output', content: '║           NEXUS OS — Terminal v0.1           ║' },
    { type: 'output', content: '║     Type "help" for available commands        ║' },
    { type: 'output', content: '╚══════════════════════════════════════════════╝' },
    { type: 'output', content: '' },
  ])
  const [input, setInput] = useState('')
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    inputRef.current?.focus()
  }, [])

  // Auto-scroll
  useEffect(() => {
    if (terminalRef.current) {
      terminalRef.current.scrollTop = terminalRef.current.scrollHeight
    }
  }, [lines])

  const handleCommand = (cmd: string) => {
    setLines((prev) => [...prev, { type: 'input', content: `❯ ${cmd}` }])

    // Simple command simulation
    switch (cmd.trim().toLowerCase()) {
      case 'help':
        setLines((prev) => [...prev,
          { type: 'output', content: 'Available commands:' },
          { type: 'output', content: '  help     — Show this help message' },
          { type: 'output', content: '  clear    — Clear terminal' },
          { type: 'output', content: '  status   — Show system status' },
          { type: 'output', content: '  agents   — List active agents' },
          { type: 'output', content: '  models   — List configured models' },
          { type: 'output', content: '  memory   — Show memory stats' },
          { type: 'output', content: '' },
          { type: 'output', content: 'Full terminal (SSH, Docker, WSL) will be available when the backend connects.' },
        ])
        break
      case 'clear':
        setLines([])
        break
      case 'status':
        setLines((prev) => [...prev,
          { type: 'output', content: '┌─ System Status ─────────────────────────────┐' },
          { type: 'output', content: '│ Brain:    ● Idle                             │' },
          { type: 'output', content: '│ Backend:  ○ Disconnected (start with docker) │' },
          { type: 'output', content: '│ Models:   11 configured, 0 online            │' },
          { type: 'output', content: '│ Agents:   16 defined, 0 active               │' },
          { type: 'output', content: '│ Memory:   0 entries                           │' },
          { type: 'output', content: '└─────────────────────────────────────────────┘' },
        ])
        break
      case 'agents':
        setLines((prev) => [...prev,
          { type: 'output', content: 'Agent Pool (16 agents):' },
          { type: 'output', content: '  CEO Agent ............. idle' },
          { type: 'output', content: '  Planner ............... idle' },
          { type: 'output', content: '  Coding Agent .......... idle' },
          { type: 'output', content: '  Research Agent ........ idle' },
          { type: 'output', content: '  Debugger .............. idle' },
          { type: 'output', content: '  ... and 11 more' },
        ])
        break
      case 'models':
        setLines((prev) => [...prev,
          { type: 'output', content: 'Model Hub (11 models):' },
          { type: 'output', content: '  OpenAI:    GPT-4o, GPT-4o Mini, o3, Codex' },
          { type: 'output', content: '  Anthropic: Claude Opus 4, Sonnet 4, Haiku 3.5' },
          { type: 'output', content: '  Ollama:    Llama 3.2, Qwen 2.5, DeepSeek R1, Hermes 3' },
        ])
        break
      default:
        if (cmd.trim()) {
          setLines((prev) => [...prev,
            { type: 'error', content: `nexus: command not found: ${cmd}` },
            { type: 'output', content: 'Backend terminal not connected. Run "docker compose up" first.' },
          ])
        }
    }
    setInput('')
  }

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter') {
      handleCommand(input)
    }
  }

  return (
    <div className="h-full flex flex-col gap-3">
      {/* Tab bar */}
      <div className="flex items-center gap-1">
        {tabs.map((tab) => (
          <div
            key={tab.id}
            className={cn('flex items-center gap-2 px-3 py-1.5 rounded-t-lg text-xs cursor-pointer')}
            style={{
              background: tab.isActive ? 'var(--bg-surface)' : 'transparent',
              color: tab.isActive ? 'var(--text-primary)' : 'var(--text-muted)',
              border: tab.isActive ? '1px solid var(--border-default)' : '1px solid transparent',
              borderBottom: 'none',
            }}
          >
            <TerminalIcon size={12} />
            {tab.title}
            <button style={{ background: 'transparent', border: 'none', cursor: 'pointer', color: 'var(--text-ghost)' }}>
              <X size={10} />
            </button>
          </div>
        ))}
        <button
          className="p-1.5 rounded-lg transition-colors"
          style={{ background: 'transparent', border: 'none', cursor: 'pointer', color: 'var(--text-ghost)' }}
        >
          <Plus size={14} />
        </button>
      </div>

      {/* Terminal body */}
      <div
        className="flex-1 glass-panel overflow-hidden flex flex-col cursor-text"
        onClick={() => inputRef.current?.focus()}
      >
        <div ref={terminalRef} className="flex-1 overflow-y-auto p-4">
          {lines.map((line, i) => (
            <div
              key={i}
              className="text-xs leading-relaxed"
              style={{
                fontFamily: 'var(--font-mono)',
                color: line.type === 'input' ? 'var(--accent-cyan)'
                     : line.type === 'error' ? 'var(--accent-rose)'
                     : 'var(--text-secondary)',
                whiteSpace: 'pre',
              }}
            >
              {line.content}
            </div>
          ))}

          {/* Input line */}
          <div className="flex items-center gap-2 text-xs" style={{ fontFamily: 'var(--font-mono)' }}>
            <span style={{ color: 'var(--accent-indigo)' }}>nexus</span>
            <span style={{ color: 'var(--text-ghost)' }}>:</span>
            <span style={{ color: 'var(--accent-cyan)' }}>~</span>
            <span style={{ color: 'var(--text-ghost)' }}>❯</span>
            <input
              ref={inputRef}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={handleKeyDown}
              className="flex-1 bg-transparent border-none outline-none text-xs"
              style={{ color: 'var(--text-primary)', fontFamily: 'var(--font-mono)' }}
              spellCheck={false}
              autoComplete="off"
            />
          </div>
        </div>
      </div>
    </div>
  )
}
