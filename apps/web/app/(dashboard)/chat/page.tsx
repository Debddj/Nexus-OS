'use client'

import { useState, useRef, useEffect } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { useChatStore, useModelStore } from '@/stores'
import {
  Send, Plus, ChevronDown, Bot, User, Loader2,
  Sparkles, Copy, Check, RotateCcw,
} from 'lucide-react'
import { cn, formatRelativeTime, getProviderColor, getProviderName } from '@/lib/utils'
import ReactMarkdown from 'react-markdown'
import type { Message } from '@/types'

export default function ChatPage() {
  const {
    conversations, activeConversationId, messages, isStreaming,
    streamingContent, selectedModelId, setSelectedModel,
    setActiveConversation, addMessage,
  } = useChatStore()
  const { models } = useModelStore()
  const [input, setInput] = useState('')
  const [isModelDropdownOpen, setIsModelDropdownOpen] = useState(false)
  const [copiedId, setCopiedId] = useState<string | null>(null)
  const messagesEndRef = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  const activeMessages = activeConversationId
    ? messages[activeConversationId] || []
    : []

  const selectedModel = models.find((m) => m.id === selectedModelId) || {
    id: selectedModelId,
    displayName: selectedModelId,
    provider: 'anthropic',
  }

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

  const handleSend = () => {
    if (!input.trim() || isStreaming) return
    const userMessage: Message = {
      id: crypto.randomUUID(),
      conversationId: activeConversationId || 'default',
      role: 'user',
      content: input.trim(),
      createdAt: new Date().toISOString(),
    }
    addMessage(userMessage.conversationId, userMessage)
    setInput('')

    // Simulate assistant response (will be replaced with real WebSocket call)
    setTimeout(() => {
      const assistantMessage: Message = {
        id: crypto.randomUUID(),
        conversationId: userMessage.conversationId,
        role: 'assistant',
        content: `This is a placeholder response from **${selectedModel.displayName}**. The backend WebSocket connection will replace this with real streaming inference.\n\nYour message was: "${userMessage.content}"`,
        modelId: selectedModelId,
        tokenUsage: { promptTokens: 0, completionTokens: 0, totalTokens: 0 },
        createdAt: new Date().toISOString(),
      }
      addMessage(assistantMessage.conversationId, assistantMessage)
    }, 800)
  }

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      handleSend()
    }
  }

  const copyToClipboard = (text: string, id: string) => {
    navigator.clipboard.writeText(text)
    setCopiedId(id)
    setTimeout(() => setCopiedId(null), 2000)
  }

  return (
    <div className="h-full flex">
      {/* ── Conversation Sidebar ──────────────────────────── */}
      <div
        className="w-64 flex flex-col glass"
        style={{
          borderRight: '1px solid var(--border-subtle)',
          borderRadius: 'var(--radius-lg) 0 0 var(--radius-lg)',
        }}
      >
        <div className="p-3 flex items-center justify-between"
             style={{ borderBottom: '1px solid var(--border-subtle)' }}>
          <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
            Conversations
          </span>
          <button
            className="p-1 rounded-md transition-colors"
            style={{
              background: 'transparent',
              border: 'none',
              color: 'var(--text-muted)',
              cursor: 'pointer',
            }}
            title="New Conversation"
          >
            <Plus size={14} />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-2">
          {conversations.length === 0 && (
            <div className="flex flex-col items-center justify-center h-full gap-2 px-4">
              <MessageSquareIcon />
              <p className="text-xs text-center" style={{ color: 'var(--text-ghost)' }}>
                No conversations yet. Start chatting!
              </p>
            </div>
          )}
          {conversations.map((conv) => (
            <button
              key={conv.id}
              onClick={() => setActiveConversation(conv.id)}
              className={cn(
                'w-full text-left p-2.5 rounded-lg mb-1 transition-all text-xs',
              )}
              style={{
                background: activeConversationId === conv.id ? 'var(--bg-active)' : 'transparent',
                color: activeConversationId === conv.id ? 'var(--text-primary)' : 'var(--text-secondary)',
                border: 'none',
                cursor: 'pointer',
              }}
            >
              <p className="font-medium truncate">{conv.title || 'New Conversation'}</p>
              <p className="mt-0.5 truncate" style={{ color: 'var(--text-ghost)' }}>
                {formatRelativeTime(conv.updatedAt)}
              </p>
            </button>
          ))}
        </div>
      </div>

      {/* ── Main Chat Area ────────────────────────────────── */}
      <div className="flex-1 flex flex-col">
        {/* Messages */}
        <div className="flex-1 overflow-y-auto p-6">
          {activeMessages.length === 0 && !isStreaming && (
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
                  Chat with any AI model. The Central Brain will route your request
                  to the best model and agent for the task.
                </p>
              </motion.div>
            </div>
          )}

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
                  className={cn('max-w-[70%] rounded-xl px-4 py-3', msg.role === 'user' ? '' : '')}
                  style={{
                    background: msg.role === 'user' ? 'var(--accent-indigo-glow)' : 'var(--bg-surface)',
                    border: `1px solid ${msg.role === 'user'
                      ? 'rgba(99,102,241,0.2)'
                      : 'var(--border-default)'}`,
                  }}
                >
                  <div className="text-sm prose prose-invert prose-sm max-w-none"
                       style={{ color: 'var(--text-primary)' }}>
                    <ReactMarkdown>{msg.content}</ReactMarkdown>
                  </div>

                  {/* Message metadata */}
                  <div className="flex items-center gap-2 mt-2 pt-2"
                       style={{ borderTop: '1px solid var(--border-subtle)' }}>
                    {msg.modelId && (
                      <span className="text-[10px] px-1.5 py-0.5 rounded"
                            style={{
                              background: 'var(--bg-hover)',
                              color: 'var(--text-ghost)',
                              fontFamily: 'var(--font-mono)',
                            }}>
                        {msg.modelId}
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

          {/* Streaming indicator */}
          {isStreaming && (
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              className="flex items-center gap-2 pl-10"
            >
              <Loader2 size={14} className="animate-spin" style={{ color: 'var(--accent-indigo)' }} />
              <span className="text-xs" style={{ color: 'var(--text-muted)' }}>Thinking...</span>
            </motion.div>
          )}

          <div ref={messagesEndRef} />
        </div>

        {/* ── Input Area ──────────────────────────────────── */}
        <div className="p-4 pt-2">
          <div
            className="glass-panel p-3"
            style={{ borderColor: 'var(--border-strong)' }}
          >
            {/* Model selector */}
            <div className="flex items-center gap-2 mb-2">
              <div className="relative">
                <button
                  onClick={() => setIsModelDropdownOpen(!isModelDropdownOpen)}
                  className="flex items-center gap-1.5 px-2 py-1 rounded-md text-xs transition-colors"
                  style={{
                    background: 'var(--bg-hover)',
                    border: '1px solid var(--border-default)',
                    color: 'var(--text-secondary)',
                    cursor: 'pointer',
                  }}
                >
                  <div
                    className="w-2 h-2 rounded-full"
                    style={{ background: getProviderColor(selectedModel.provider) }}
                  />
                  {selectedModel.displayName}
                  <ChevronDown size={12} />
                </button>

                {/* Model dropdown */}
                <AnimatePresence>
                  {isModelDropdownOpen && (
                    <motion.div
                      className="absolute bottom-full left-0 mb-2 w-56 glass-panel-elevated p-1.5 overflow-y-auto"
                      style={{ maxHeight: '300px', zIndex: 50 }}
                      initial={{ opacity: 0, y: 5, scale: 0.98 }}
                      animate={{ opacity: 1, y: 0, scale: 1 }}
                      exit={{ opacity: 0, y: 5, scale: 0.98 }}
                    >
                      {(models.length > 0 ? models : defaultModels).map((model) => (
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
                          <div>
                            <p style={{ color: 'var(--text-primary)' }}>{model.displayName}</p>
                            <p className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                              {getProviderName(model.provider)}
                            </p>
                          </div>
                        </button>
                      ))}
                    </motion.div>
                  )}
                </AnimatePresence>
              </div>
            </div>

            {/* Text input */}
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
                onClick={handleSend}
                disabled={!input.trim() || isStreaming}
                className="p-2 rounded-lg transition-all flex-shrink-0"
                style={{
                  background: input.trim() ? 'var(--accent-indigo)' : 'var(--bg-active)',
                  color: input.trim() ? '#fff' : 'var(--text-ghost)',
                  border: 'none',
                  cursor: input.trim() ? 'pointer' : 'default',
                  opacity: input.trim() ? 1 : 0.5,
                }}
              >
                <Send size={16} />
              </button>
            </div>

            {/* Hints */}
            <div className="flex items-center gap-3 mt-2 pt-2"
                 style={{ borderTop: '1px solid var(--border-subtle)' }}>
              <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                Enter to send · Shift+Enter for new line · ⌘+Shift+Enter for specific model
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}

function MessageSquareIcon() {
  return (
    <div className="w-10 h-10 rounded-xl flex items-center justify-center"
         style={{ background: 'var(--bg-active)', border: '1px solid var(--border-default)' }}>
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
           strokeWidth="1.5" style={{ color: 'var(--text-ghost)' }}>
        <path d="m3 21 1.9-5.7a8.5 8.5 0 1 1 3.8 3.8z" />
      </svg>
    </div>
  )
}

// Default models to show before backend connects
const defaultModels = [
  { id: 'claude-sonnet-4', displayName: 'Claude Sonnet 4', provider: 'anthropic' as const },
  { id: 'claude-opus-4', displayName: 'Claude Opus 4', provider: 'anthropic' as const },
  { id: 'gpt-4o', displayName: 'GPT-4o', provider: 'openai' as const },
  { id: 'o3', displayName: 'o3', provider: 'openai' as const },
  { id: 'gpt-4o-mini', displayName: 'GPT-4o Mini', provider: 'openai' as const },
  { id: 'llama3.2', displayName: 'Llama 3.2', provider: 'ollama' as const },
  { id: 'qwen2.5-coder', displayName: 'Qwen 2.5 Coder', provider: 'ollama' as const },
  { id: 'deepseek-r1', displayName: 'DeepSeek R1', provider: 'ollama' as const },
]
