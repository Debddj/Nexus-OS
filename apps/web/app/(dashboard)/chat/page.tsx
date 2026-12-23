'use client'

import { useCallback, useEffect, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import {
  Bot,
  Check,
  ChevronDown,
  Copy,
  Loader2,
  MessageSquare,
  Plus,
  Route,
  Send,
  Sparkles,
  Trash2,
  User,
} from 'lucide-react'
import ReactMarkdown from 'react-markdown'
import { useChatStore, useModelStore } from '@/stores'
import { api, isApiError } from '@/services/api'
import { EmptyState, ErrorBanner, LoadingState } from '@/components/ui/async-state'
import { cn, formatRelativeTime, getProviderColor, getProviderName } from '@/lib/utils'

export default function ChatPage() {
  const {
    conversations,
    activeConversationId,
    messages,
    isStreaming,
    streamingContent,
    selectedModelId,
    setConversations,
    removeConversation,
    setSelectedModel,
    setActiveConversation,
    setMessages,
    addMessage,
    setStreaming,
    clearStream,
  } = useChatStore()
  const { models, setModels } = useModelStore()

  const [input, setInput] = useState('')
  const [isModelDropdownOpen, setIsModelDropdownOpen] = useState(false)
  const [copiedId, setCopiedId] = useState<string | null>(null)
  const [loadingList, setLoadingList] = useState(true)
  const [loadingMessages, setLoadingMessages] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const messagesEndRef = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  const activeMessages = activeConversationId
    ? messages[activeConversationId] || []
    : []

  const isAutoRouting = selectedModelId === 'auto'
  const selectedModel = isAutoRouting
    ? undefined
    : models.find((m) => m.id === selectedModelId) || models[0]

  const loadInitialData = useCallback(async () => {
    setLoadingList(true)
    setError(null)
    try {
      const [convList, modelList] = await Promise.all([
        api.chat.listConversations(),
        api.models.list(),
      ])
      setConversations(convList)
      setModels(modelList)
      if (
        selectedModelId !== 'auto' &&
        modelList.length > 0 &&
        !modelList.some((m) => m.id === selectedModelId)
      ) {
        setSelectedModel('auto')
      }
      if (!activeConversationId && convList.length > 0) {
        setActiveConversation(convList[0].id)
      }
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to load chat workspace')
    } finally {
      setLoadingList(false)
    }
  }, [activeConversationId, selectedModelId, setActiveConversation, setConversations, setModels, setSelectedModel])

  useEffect(() => {
    void loadInitialData()
  }, [loadInitialData])

  // Load messages when activeConversationId changes
  useEffect(() => {
    if (!activeConversationId) return
    if (messages[activeConversationId]) return

    let cancelled = false
    setLoadingMessages(true)
    api.chat
      .getConversation(activeConversationId)
      .then((res) => {
        if (!cancelled) {
          setMessages(activeConversationId, res.messages)
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(isApiError(err) ? err.detail : 'Failed to load conversation messages')
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingMessages(false)
      })

    return () => {
      cancelled = true
    }
  }, [activeConversationId, messages, setMessages])

  // Auto-scroll to bottom
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [activeMessages.length, streamingContent])

  // Auto-resize textarea
  useEffect(() => {
    if (textareaRef.current) {
      textareaRef.current.style.height = 'auto'
      textareaRef.current.style.height = Math.min(textareaRef.current.scrollHeight, 160) + 'px'
    }
  }, [input])

  const handleNewConversation = () => {
    setError(null)
    setActiveConversation(null)
    textareaRef.current?.focus()
  }

  const handleDeleteConversation = async (id: string, e: React.MouseEvent) => {
    e.stopPropagation()
    setError(null)
    try {
      await api.chat.deleteConversation(id)
      removeConversation(id)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to delete conversation')
    }
  }

  const handleSend = async () => {
    const trimmed = input.trim()
    if (!trimmed || isStreaming) return

    setError(null)
    setInput('')
    setStreaming(true)
    clearStream()

    const modelToUse = isAutoRouting ? 'auto' : selectedModel?.id || selectedModelId || 'auto'
    const convId = activeConversationId

    try {
      const result = await api.chat.sendMessage(trimmed, modelToUse, convId ?? undefined)
      const targetConvId = result.conversationId || convId
      if (targetConvId) {
        if (targetConvId !== convId) {
          setActiveConversation(targetConvId)
        }
        addMessage(targetConvId, {
          id: crypto.randomUUID(),
          conversationId: targetConvId,
          role: 'user',
          content: trimmed,
          createdAt: new Date().toISOString(),
        })
        addMessage(targetConvId, result.message)
      }

      const updatedConvs = await api.chat.listConversations()
      setConversations(updatedConvs)
      if (targetConvId) {
        const detail = await api.chat.getConversation(targetConvId)
        setMessages(targetConvId, detail.messages)
      }
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to send message')
    } finally {
      setStreaming(false)
      clearStream()
    }
  }

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      void handleSend()
    }
  }

  const copyToClipboard = (text: string, id: string) => {
    navigator.clipboard.writeText(text)
    setCopiedId(id)
    setTimeout(() => setCopiedId(null), 2000)
  }

  return (
    <div className="h-full flex gap-0.5">
      {/* ── Conversation Sidebar ──────────────────────────── */}
      <div
        className="w-64 flex flex-col glass"
        style={{
          borderRight: '1px solid var(--border-subtle)',
          borderRadius: 'var(--radius-lg) 0 0 var(--radius-lg)',
        }}
      >
        <div
          className="p-3 flex items-center justify-between"
          style={{ borderBottom: '1px solid var(--border-subtle)' }}
        >
          <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
            Conversations
          </span>
          <button
            onClick={handleNewConversation}
            className="p-1 rounded-md transition-colors hover:bg-white/5"
            style={{
              background: 'transparent',
              border: 'none',
              color: 'var(--text-muted)',
              cursor: 'pointer',
            }}
            title="New Conversation"
            aria-label="New Conversation"
          >
            <Plus size={14} />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-2">
          {loadingList ? (
            <LoadingState label="Loading chats..." />
          ) : conversations.length === 0 ? (
            <EmptyState
              title="No conversations yet"
              description="Start a new chat below to persist history."
              icon={<MessageSquare size={16} />}
            />
          ) : (
            conversations.map((conv) => (
              <div
                key={conv.id}
                onClick={() => setActiveConversation(conv.id)}
                className="group flex items-center justify-between w-full text-left p-2.5 rounded-lg mb-1 transition-all text-xs cursor-pointer"
                style={{
                  background: activeConversationId === conv.id ? 'var(--bg-active)' : 'transparent',
                  color: activeConversationId === conv.id ? 'var(--text-primary)' : 'var(--text-secondary)',
                }}
              >
                <div className="min-w-0 flex-1 pr-2">
                  <p className="font-medium truncate">{conv.title || 'New Conversation'}</p>
                  <p className="mt-0.5 text-[10px] truncate" style={{ color: 'var(--text-ghost)' }}>
                    {formatRelativeTime(conv.updatedAt)}
                  </p>
                </div>
                <button
                  onClick={(e) => void handleDeleteConversation(conv.id, e)}
                  className="opacity-0 group-hover:opacity-100 p-1 rounded transition-opacity"
                  style={{
                    background: 'transparent',
                    border: 'none',
                    color: 'var(--text-muted)',
                    cursor: 'pointer',
                  }}
                  title="Delete conversation"
                  aria-label="Delete conversation"
                >
                  <Trash2 size={12} />
                </button>
              </div>
            ))
          )}
        </div>
      </div>

      {/* ── Main Chat Area ────────────────────────────────── */}
      <div className="flex-1 flex flex-col glass-panel" style={{ borderRadius: '0 var(--radius-lg) var(--radius-lg) 0' }}>
        {error && (
          <div className="p-3 pb-0">
            <ErrorBanner message={error} onRetry={() => void loadInitialData()} />
          </div>
        )}

        {/* Messages */}
        <div className="flex-1 overflow-y-auto p-6">
          {loadingMessages ? (
            <LoadingState label="Loading conversation..." />
          ) : activeMessages.length === 0 && !isStreaming ? (
            <div className="h-full flex flex-col items-center justify-center gap-4">
              <motion.div
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                className="flex flex-col items-center gap-3"
              >
                <div
                  className="w-16 h-16 rounded-2xl flex items-center justify-center"
                  style={{
                    background: 'var(--accent-indigo-glow)',
                    border: '1px solid rgba(99,102,241,0.2)',
                  }}
                >
                  <Sparkles size={24} style={{ color: 'var(--accent-indigo)' }} />
                </div>
                <h2 className="text-heading" style={{ color: 'var(--text-primary)' }}>
                  Start a Conversation
                </h2>
                <p className="text-caption max-w-md text-center">
                  Use Intelligent Routing (Auto) or pick a specific model. Every turn logs usage, latency, and fallbacks.
                </p>
              </motion.div>
            </div>
          ) : null}

          <AnimatePresence mode="popLayout">
            {activeMessages.map((msg) => (
              <motion.div
                key={msg.id}
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                className={cn('flex gap-3 mb-4', msg.role === 'user' ? 'justify-end' : '')}
              >
                {msg.role !== 'user' && (
                  <div
                    className="w-7 h-7 rounded-lg flex items-center justify-center flex-shrink-0 mt-1"
                    style={{
                      background: 'var(--accent-indigo-glow)',
                      border: '1px solid rgba(99,102,241,0.2)',
                    }}
                  >
                    <Bot size={14} style={{ color: 'var(--accent-indigo)' }} />
                  </div>
                )}

                <div
                  className="max-w-[70%] rounded-xl px-4 py-3"
                  style={{
                    background: msg.role === 'user' ? 'var(--accent-indigo-glow)' : 'var(--bg-surface)',
                    border: `1px solid ${msg.role === 'user'
                      ? 'rgba(99,102,241,0.2)'
                      : 'var(--border-default)'}`,
                  }}
                >
                  <div
                    className="text-sm prose prose-invert prose-sm max-w-none"
                    style={{ color: 'var(--text-primary)' }}
                  >
                    <ReactMarkdown>{msg.content}</ReactMarkdown>
                  </div>

                  {/* Message metadata: routed model + fallback badge */}
                  <div
                    className="flex items-center gap-2 mt-2 pt-2 flex-wrap"
                    style={{ borderTop: '1px solid var(--border-subtle)' }}
                  >
                    {(msg.routedModelId || msg.modelId) && (
                      <span
                        className="text-[10px] px-1.5 py-0.5 rounded"
                        style={{
                          background: 'var(--bg-hover)',
                          color: 'var(--accent-cyan)',
                          fontFamily: 'var(--font-mono)',
                        }}
                        title={msg.routingReason}
                      >
                        {msg.routedModelId || msg.modelId}
                      </span>
                    )}
                    {msg.fallbackUsed && (
                      <span
                        className="text-[10px] px-1.5 py-0.5 rounded"
                        style={{
                          background: 'var(--accent-amber-glow)',
                          color: 'var(--accent-amber)',
                          fontFamily: 'var(--font-mono)',
                        }}
                      >
                        fallback
                      </span>
                    )}
                    {msg.providerStatus === 'degraded' && (
                      <span
                        className="text-[10px] px-1.5 py-0.5 rounded"
                        style={{
                          background: 'var(--accent-rose-glow)',
                          color: 'var(--accent-rose)',
                          fontFamily: 'var(--font-mono)',
                        }}
                      >
                        offline/degraded
                      </span>
                    )}
                    <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                      {formatRelativeTime(msg.createdAt)}
                    </span>
                    <div className="flex-1" />
                    <button
                      onClick={() => copyToClipboard(msg.content, msg.id)}
                      className="p-0.5 rounded transition-colors"
                      style={{
                        background: 'transparent',
                        border: 'none',
                        cursor: 'pointer',
                        color: 'var(--text-ghost)',
                      }}
                      aria-label="Copy message"
                    >
                      {copiedId === msg.id ? <Check size={11} /> : <Copy size={11} />}
                    </button>
                  </div>
                </div>

                {msg.role === 'user' && (
                  <div
                    className="w-7 h-7 rounded-lg flex items-center justify-center flex-shrink-0 mt-1"
                    style={{
                      background: 'var(--bg-active)',
                      border: '1px solid var(--border-default)',
                    }}
                  >
                    <User size={14} style={{ color: 'var(--text-secondary)' }} />
                  </div>
                )}
              </motion.div>
            ))}
          </AnimatePresence>

          {isStreaming && (
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              className="flex items-start gap-3 mb-4"
            >
              <div
                className="w-7 h-7 rounded-lg flex items-center justify-center flex-shrink-0 mt-1"
                style={{
                  background: 'var(--accent-indigo-glow)',
                  border: '1px solid rgba(99,102,241,0.2)',
                }}
              >
                <Loader2 size={14} className="animate-spin" style={{ color: 'var(--accent-indigo)' }} />
              </div>
              <div
                className="max-w-[70%] rounded-xl px-4 py-3 text-sm"
                style={{
                  background: 'var(--bg-surface)',
                  border: '1px solid var(--border-default)',
                  color: 'var(--text-secondary)',
                }}
              >
                {streamingContent ? (
                  <ReactMarkdown>{streamingContent}</ReactMarkdown>
                ) : (
                  <span className="text-xs" style={{ color: 'var(--text-muted)' }}>
                    Routing & thinking...
                  </span>
                )}
              </div>
            </motion.div>
          )}

          <div ref={messagesEndRef} />
        </div>

        {/* ── Input Area ──────────────────────────────────── */}
        <div className="p-4 pt-2">
          <div className="glass-panel p-3" style={{ borderColor: 'var(--border-strong)' }}>
            {/* Model selector with Auto Intelligent Routing */}
            <div className="flex items-center gap-2 mb-2">
              <div className="relative">
                <button
                  onClick={() => setIsModelDropdownOpen(!isModelDropdownOpen)}
                  className="flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs transition-colors"
                  style={{
                    background: isAutoRouting ? 'var(--accent-indigo-glow)' : 'var(--bg-hover)',
                    border: `1px solid ${isAutoRouting ? 'rgba(99,102,241,0.3)' : 'var(--border-default)'}`,
                    color: isAutoRouting ? 'var(--accent-indigo-light)' : 'var(--text-secondary)',
                    cursor: 'pointer',
                  }}
                >
                  {isAutoRouting ? (
                    <Route size={12} style={{ color: 'var(--accent-indigo-light)' }} />
                  ) : (
                    <div
                      className="w-2 h-2 rounded-full"
                      style={{ background: getProviderColor(selectedModel?.provider || 'custom') }}
                    />
                  )}
                  {isAutoRouting
                    ? 'Auto (Intelligent Routing)'
                    : selectedModel?.displayName || selectedModelId || 'Select model'}
                  <ChevronDown size={12} />
                </button>

                <AnimatePresence>
                  {isModelDropdownOpen && (
                    <motion.div
                      className="absolute bottom-full left-0 mb-2 w-64 glass-panel-elevated p-1.5 overflow-y-auto"
                      style={{ maxHeight: '320px', zIndex: 50 }}
                      initial={{ opacity: 0, y: 5, scale: 0.98 }}
                      animate={{ opacity: 1, y: 0, scale: 1 }}
                      exit={{ opacity: 0, y: 5, scale: 0.98 }}
                    >
                      <button
                        onClick={() => {
                          setSelectedModel('auto')
                          setIsModelDropdownOpen(false)
                        }}
                        className="w-full flex items-center gap-2 px-2.5 py-2 rounded-md text-xs text-left transition-colors mb-1"
                        style={{
                          background: isAutoRouting ? 'var(--bg-active)' : 'transparent',
                          color: 'var(--text-primary)',
                          border: 'none',
                          cursor: 'pointer',
                        }}
                      >
                        <Route size={13} style={{ color: 'var(--accent-indigo-light)', flexShrink: 0 }} />
                        <div>
                          <p style={{ color: 'var(--text-primary)' }}>Auto · Intelligent Routing</p>
                          <p className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                            Selects best model & fallback chain
                          </p>
                        </div>
                      </button>

                      <div className="h-px my-1" style={{ background: 'var(--border-subtle)' }} />

                      {models.length === 0 ? (
                        <p className="px-2.5 py-2 text-xs" style={{ color: 'var(--text-muted)' }}>
                          No specific models loaded
                        </p>
                      ) : (
                        models.map((model) => (
                          <button
                            key={model.id}
                            onClick={() => {
                              setSelectedModel(model.id)
                              setIsModelDropdownOpen(false)
                            }}
                            className="w-full flex items-center gap-2 px-2.5 py-2 rounded-md text-xs text-left transition-colors"
                            style={{
                              background: model.id === selectedModelId ? 'var(--bg-active)' : 'transparent',
                              color: 'var(--text-secondary)',
                              border: 'none',
                              cursor: 'pointer',
                            }}
                          >
                            <div
                              className="w-2 h-2 rounded-full flex-shrink-0"
                              style={{ background: getProviderColor(model.provider) }}
                            />
                            <div className="min-w-0 flex-1">
                              <p className="truncate" style={{ color: 'var(--text-primary)' }}>
                                {model.displayName}
                              </p>
                              <p className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                                {getProviderName(model.provider)} · {model.status}
                              </p>
                            </div>
                          </button>
                        ))
                      )}
                    </motion.div>
                  )}
                </AnimatePresence>
              </div>
            </div>

            <div className="flex items-end gap-2">
              <textarea
                ref={textareaRef}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder="Message Nexus..."
                rows={1}
                className="flex-1 resize-none bg-transparent border-none outline-none text-sm"
                style={{
                  color: 'var(--text-primary)',
                  fontFamily: 'var(--font-sans)',
                  maxHeight: '160px',
                }}
              />
              <button
                onClick={() => void handleSend()}
                disabled={!input.trim() || isStreaming}
                className="p-2 rounded-lg transition-all flex-shrink-0"
                style={{
                  background: input.trim() && !isStreaming ? 'var(--accent-indigo)' : 'var(--bg-active)',
                  color: input.trim() && !isStreaming ? '#fff' : 'var(--text-ghost)',
                  border: 'none',
                  cursor: input.trim() && !isStreaming ? 'pointer' : 'default',
                  opacity: input.trim() && !isStreaming ? 1 : 0.5,
                }}
                aria-label="Send message"
              >
                <Send size={16} />
              </button>
            </div>

            <div
              className="flex items-center gap-3 mt-2 pt-2"
              style={{ borderTop: '1px solid var(--border-subtle)' }}
            >
              <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                Enter to send · Shift+Enter for new line
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
