'use client'

import { useEffect, useRef } from 'react'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'

export interface TerminalViewportHandle {
  write: (data: string) => void
  writeln: (data: string) => void
  clear: () => void
  focus: () => void
  fit: () => { cols: number; rows: number } | null
  getDimensions: () => { cols: number; rows: number }
}

export interface TerminalViewportProps {
  sessionId: string
  isActive?: boolean
  onData: (data: string) => void
  onResize?: (cols: number, rows: number) => void
  registerHandle?: (sessionId: string, handle: TerminalViewportHandle | null) => void
}

export function TerminalViewport({
  sessionId,
  isActive = true,
  onData,
  onResize,
  registerHandle,
}: TerminalViewportProps) {
  const containerRef = useRef<HTMLDivElement>(null)
  const termRef = useRef<Terminal | null>(null)
  const fitAddonRef = useRef<FitAddon | null>(null)

  const onDataRef = useRef(onData)
  const onResizeRef = useRef(onResize)
  const registerHandleRef = useRef(registerHandle)

  useEffect(() => {
    onDataRef.current = onData
  }, [onData])

  useEffect(() => {
    onResizeRef.current = onResize
  }, [onResize])

  useEffect(() => {
    registerHandleRef.current = registerHandle
  }, [registerHandle])

  useEffect(() => {
    const container = containerRef.current
    if (!container) return

    const term = new Terminal({
      cursorBlink: true,
      cursorStyle: 'block',
      fontSize: 13,
      lineHeight: 1.35,
      fontFamily: "'JetBrains Mono', 'Fira Code', 'Cascadia Code', monospace",
      scrollback: 5000,
      convertEol: false,
      allowTransparency: true,
      theme: {
        background: '#050508',
        foreground: '#e8eaed',
        cursor: '#22d3ee',
        cursorAccent: '#050508',
        selectionBackground: 'rgba(99, 102, 241, 0.35)',
        black: '#111827',
        red: '#fb7185',
        green: '#34d399',
        yellow: '#fbbf24',
        blue: '#6366f1',
        magenta: '#a78bfa',
        cyan: '#22d3ee',
        white: '#e8eaed',
        brightBlack: '#4b5563',
        brightRed: '#fda4af',
        brightGreen: '#6ee7b7',
        brightYellow: '#fcd34d',
        brightBlue: '#818cf8',
        brightMagenta: '#c4b5fd',
        brightCyan: '#67e8f9',
        brightWhite: '#ffffff',
      },
    })

    const fitAddon = new FitAddon()
    term.loadAddon(fitAddon)
    term.open(container)

    termRef.current = term
    fitAddonRef.current = fitAddon

    const safeFit = (): { cols: number; rows: number } | null => {
      try {
        if (container.clientWidth === 0 || container.clientHeight === 0) {
          return null
        }
        fitAddon.fit()
        return { cols: term.cols, rows: term.rows }
      } catch {
        return null
      }
    }

    const handle: TerminalViewportHandle = {
      write: (data: string) => {
        term.write(data)
      },
      writeln: (data: string) => {
        term.writeln(data)
      },
      clear: () => {
        term.clear()
      },
      focus: () => {
        term.focus()
      },
      fit: safeFit,
      getDimensions: () => ({ cols: term.cols, rows: term.rows }),
    }

    const dataDisposable = term.onData((data) => {
      onDataRef.current(data)
    })

    const resizeDisposable = term.onResize(({ cols, rows }) => {
      onResizeRef.current?.(cols, rows)
    })

    let rafId: number | null = requestAnimationFrame(() => {
      const dims = safeFit()
      if (dims) {
        onResizeRef.current?.(dims.cols, dims.rows)
      }
    })

    const resizeObserver = new ResizeObserver(() => {
      if (rafId !== null) {
        cancelAnimationFrame(rafId)
      }
      rafId = requestAnimationFrame(() => {
        safeFit()
      })
    })
    resizeObserver.observe(container)

    registerHandleRef.current?.(sessionId, handle)

    return () => {
      if (rafId !== null) {
        cancelAnimationFrame(rafId)
      }
      resizeObserver.disconnect()
      dataDisposable.dispose()
      resizeDisposable.dispose()
      registerHandleRef.current?.(sessionId, null)
      term.dispose()
      termRef.current = null
      fitAddonRef.current = null
    }
  }, [sessionId])

  useEffect(() => {
    if (!isActive) return
    const timer = requestAnimationFrame(() => {
      const container = containerRef.current
      const fitAddon = fitAddonRef.current
      const term = termRef.current
      if (container && fitAddon && term && container.clientWidth > 0 && container.clientHeight > 0) {
        try {
          fitAddon.fit()
        } catch {
          // Ignore fit errors during transition
        }
        term.focus()
      }
    })
    return () => cancelAnimationFrame(timer)
  }, [isActive])

  return (
    <div
      ref={containerRef}
      data-testid={`terminal-viewport-${sessionId}`}
      className="w-full h-full min-h-0 overflow-hidden"
      style={{ background: '#050508' }}
      onClick={() => termRef.current?.focus()}
    />
  )
}
