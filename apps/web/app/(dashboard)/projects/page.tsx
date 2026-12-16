'use client'

import { useState } from 'react'
import { motion } from 'framer-motion'
import { FolderKanban, Plus, GripVertical, ChevronRight, Clock, User, Bot } from 'lucide-react'
import { cn } from '@/lib/utils'
import type { Task, TaskStatus, TaskPriority } from '@/types'

const columns: { id: TaskStatus; label: string; color: string }[] = [
  { id: 'backlog', label: 'Backlog', color: 'var(--text-ghost)' },
  { id: 'todo', label: 'To Do', color: 'var(--accent-amber)' },
  { id: 'in_progress', label: 'In Progress', color: 'var(--accent-indigo)' },
  { id: 'review', label: 'Review', color: 'var(--accent-purple)' },
  { id: 'done', label: 'Done', color: 'var(--accent-emerald)' },
]

const priorityColors: Record<TaskPriority, string> = {
  critical: 'var(--accent-rose)',
  high: 'var(--accent-amber)',
  medium: 'var(--accent-indigo)',
  low: 'var(--text-ghost)',
}

const sampleTasks: Partial<Task>[] = [
  { id: '1', title: 'Set up Docker Compose', status: 'done', priority: 'high', labels: ['infra'], assigneeType: 'user' },
  { id: '2', title: 'Design system implementation', status: 'done', priority: 'high', labels: ['frontend'], assigneeType: 'user' },
  { id: '3', title: 'FastAPI backend scaffold', status: 'in_progress', priority: 'critical', labels: ['backend'], assigneeType: 'user' },
  { id: '4', title: 'Central Brain LangGraph implementation', status: 'in_progress', priority: 'critical', labels: ['ai', 'backend'], assigneeType: 'agent', assigneeId: 'coder' },
  { id: '5', title: 'WebSocket streaming endpoints', status: 'todo', priority: 'high', labels: ['backend'], assigneeType: 'user' },
  { id: '6', title: 'Memory architecture service', status: 'todo', priority: 'high', labels: ['backend', 'ai'], assigneeType: 'agent', assigneeId: 'architect' },
  { id: '7', title: 'Agent definitions (all 16)', status: 'backlog', priority: 'medium', labels: ['ai'], assigneeType: 'agent' },
  { id: '8', title: 'MCP ecosystem integration', status: 'backlog', priority: 'medium', labels: ['integration'], assigneeType: 'user' },
  { id: '9', title: 'Automation workflow engine', status: 'backlog', priority: 'medium', labels: ['backend'], assigneeType: 'user' },
  { id: '10', title: 'E2E testing setup', status: 'backlog', priority: 'low', labels: ['testing'], assigneeType: 'user' },
]

export default function ProjectsPage() {
  return (
    <div className="h-full flex flex-col gap-3">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-heading" style={{ color: 'var(--text-primary)' }}>Projects</h1>
          <p className="text-caption mt-0.5">Nexus OS · Phase 1</p>
        </div>
        <button className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium"
                style={{ background: 'var(--accent-indigo)', color: '#fff', border: 'none', cursor: 'pointer' }}>
          <Plus size={12} /> New Task
        </button>
      </div>

      {/* Kanban Board */}
      <div className="flex-1 flex gap-3 overflow-x-auto pb-2" style={{ minHeight: 0 }}>
        {columns.map((col) => {
          const tasks = sampleTasks.filter((t) => t.status === col.id)
          return (
            <div key={col.id} className="flex-shrink-0 w-64 flex flex-col">
              {/* Column header */}
              <div className="flex items-center justify-between px-2 py-2 mb-2">
                <div className="flex items-center gap-2">
                  <div className="w-2 h-2 rounded-full" style={{ background: col.color }} />
                  <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                    {col.label}
                  </span>
                  <span className="text-[10px] px-1.5 py-0.5 rounded-full"
                        style={{ background: 'var(--bg-active)', color: 'var(--text-ghost)' }}>
                    {tasks.length}
                  </span>
                </div>
                <button style={{ background: 'transparent', border: 'none', cursor: 'pointer', color: 'var(--text-ghost)' }}>
                  <Plus size={14} />
                </button>
              </div>

              {/* Tasks */}
              <div className="flex-1 flex flex-col gap-1.5 overflow-y-auto">
                {tasks.map((task, i) => (
                  <motion.div
                    key={task.id}
                    className="glass-panel p-3 cursor-pointer group"
                    initial={{ opacity: 0, y: 5 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ delay: i * 0.05 }}
                    whileHover={{ borderColor: 'var(--border-strong)', scale: 1.01 }}
                  >
                    {/* Priority indicator */}
                    <div className="flex items-center gap-1.5 mb-1.5">
                      <div className="w-1.5 h-1.5 rounded-full"
                           style={{ background: priorityColors[task.priority as TaskPriority] }} />
                      <span className="text-[9px] uppercase tracking-wider"
                            style={{ color: priorityColors[task.priority as TaskPriority] }}>
                        {task.priority}
                      </span>
                    </div>

                    <p className="text-xs font-medium mb-2" style={{ color: 'var(--text-primary)' }}>
                      {task.title}
                    </p>

                    {/* Labels */}
                    <div className="flex items-center gap-1 mb-2">
                      {task.labels?.map((label) => (
                        <span key={label} className="text-[9px] px-1.5 py-0.5 rounded"
                              style={{ background: 'var(--bg-hover)', color: 'var(--text-ghost)' }}>
                          {label}
                        </span>
                      ))}
                    </div>

                    {/* Assignee */}
                    <div className="flex items-center gap-1">
                      {task.assigneeType === 'agent' ? (
                        <Bot size={10} style={{ color: 'var(--accent-cyan)' }} />
                      ) : (
                        <User size={10} style={{ color: 'var(--text-ghost)' }} />
                      )}
                      <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>
                        {task.assigneeType === 'agent' ? task.assigneeId || 'Agent' : 'You'}
                      </span>
                    </div>
                  </motion.div>
                ))}
              </div>
            </div>
          )
        })}
      </div>
    </div>
  )
}
