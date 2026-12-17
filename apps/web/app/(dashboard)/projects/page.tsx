'use client'

import { useCallback, useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import {
  ArrowRight,
  Bot,
  FolderKanban,
  Plus,
  Trash2,
  User,
  X,
} from 'lucide-react'
import { useProjectStore } from '@/stores'
import { api, isApiError } from '@/services/api'
import { EmptyState, ErrorBanner, LoadingState } from '@/components/ui/async-state'
import type { Task, TaskPriority, TaskStatus } from '@/types'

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

export default function ProjectsPage() {
  const {
    projects,
    activeProjectId,
    tasksByProject,
    setProjects,
    setActiveProjectId,
    setTasksForProject,
    upsertTask,
    removeTask,
  } = useProjectStore()

  const [loading, setLoading] = useState(true)
  const [loadingTasks, setLoadingTasks] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const [showNewProject, setShowNewProject] = useState(false)
  const [newProjectName, setNewProjectName] = useState('')
  const [newProjectDesc, setNewProjectDesc] = useState('')
  const [creatingProject, setCreatingProject] = useState(false)

  const [showNewTask, setShowNewTask] = useState(false)
  const [newTaskTitle, setNewTaskTitle] = useState('')
  const [newTaskStatus, setNewTaskStatus] = useState<TaskStatus>('todo')
  const [newTaskPriority, setNewTaskPriority] = useState<TaskPriority>('medium')
  const [creatingTask, setCreatingTask] = useState(false)

  const loadProjects = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const list = await api.projects.list()
      setProjects(list)
      if (!activeProjectId && list.length > 0) {
        setActiveProjectId(list[0].id)
      }
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to load projects')
    } finally {
      setLoading(false)
    }
  }, [activeProjectId, setActiveProjectId, setProjects])

  useEffect(() => {
    void loadProjects()
  }, [loadProjects])

  useEffect(() => {
    if (!activeProjectId) return
    let cancelled = false
    setLoadingTasks(true)
    api.projects
      .listTasks(activeProjectId)
      .then((tasks) => {
        if (!cancelled) setTasksForProject(activeProjectId, tasks)
      })
      .catch((err) => {
        if (!cancelled) {
          setError(isApiError(err) ? err.detail : 'Failed to load project tasks')
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingTasks(false)
      })
    return () => {
      cancelled = true
    }
  }, [activeProjectId, setTasksForProject])

  const activeProject = projects.find((p) => p.id === activeProjectId)
  const tasks = activeProjectId ? tasksByProject[activeProjectId] || [] : []

  const handleCreateProject = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newProjectName.trim() || creatingProject) return
    setCreatingProject(true)
    setError(null)
    try {
      const created = await api.projects.create({
        name: newProjectName.trim(),
        description: newProjectDesc.trim() || undefined,
      })
      setProjects([created, ...projects])
      setActiveProjectId(created.id)
      setTasksForProject(created.id, [])
      setNewProjectName('')
      setNewProjectDesc('')
      setShowNewProject(false)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to create project')
    } finally {
      setCreatingProject(false)
    }
  }

  const handleCreateTask = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!activeProjectId || !newTaskTitle.trim() || creatingTask) return
    setCreatingTask(true)
    setError(null)
    try {
      const created = await api.projects.createTask(activeProjectId, {
        title: newTaskTitle.trim(),
        status: newTaskStatus,
        priority: newTaskPriority,
      })
      upsertTask(activeProjectId, created)
      setNewTaskTitle('')
      setShowNewTask(false)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to create task')
    } finally {
      setCreatingTask(false)
    }
  }

  const handleAdvanceStatus = async (task: Task) => {
    if (!activeProjectId) return
    const order: TaskStatus[] = ['backlog', 'todo', 'in_progress', 'review', 'done']
    const idx = order.indexOf(task.status)
    const nextStatus = order[(idx + 1) % order.length]
    try {
      const updated = await api.projects.updateTask(task.id, { status: nextStatus })
      upsertTask(activeProjectId, { ...task, ...updated, status: nextStatus })
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to update task')
    }
  }

  const handleDeleteProject = async (projectId: string) => {
    try {
      await api.projects.delete(projectId)
      const remaining = projects.filter((p) => p.id !== projectId)
      setProjects(remaining)
      setActiveProjectId(remaining[0]?.id ?? null)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to delete project')
    }
  }

  return (
    <div className="h-full flex flex-col gap-3">
      {/* Header */}
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div className="flex items-center gap-3">
          <div>
            <h1 className="text-heading" style={{ color: 'var(--text-primary)' }}>
              Projects
            </h1>
            <p className="text-caption mt-0.5">
              {activeProject ? activeProject.name : 'Select or create a project'}
            </p>
          </div>
          {projects.length > 0 && (
            <select
              value={activeProjectId || ''}
              onChange={(e) => setActiveProjectId(e.target.value)}
              className="px-3 py-1.5 rounded-lg text-xs"
              style={{
                background: 'var(--bg-hover)',
                border: '1px solid var(--border-default)',
                color: 'var(--text-primary)',
              }}
            >
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          )}
        </div>

        <div className="flex items-center gap-2">
          <button
            onClick={() => setShowNewProject((v) => !v)}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-secondary)',
              cursor: 'pointer',
            }}
          >
            <FolderKanban size={12} /> New Project
          </button>
          {activeProjectId && (
            <>
              <button
                onClick={() => void handleDeleteProject(activeProjectId)}
                className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium"
                style={{
                  background: 'var(--bg-hover)',
                  border: '1px solid var(--border-default)',
                  color: 'var(--accent-rose)',
                  cursor: 'pointer',
                }}
                title="Delete current project"
              >
                <Trash2 size={12} />
              </button>
              <button
                onClick={() => {
                  setNewTaskStatus('todo')
                  setShowNewTask(true)
                }}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium"
                style={{
                  background: 'var(--accent-indigo)',
                  color: '#fff',
                  border: 'none',
                  cursor: 'pointer',
                }}
              >
                <Plus size={12} /> New Task
              </button>
            </>
          )}
        </div>
      </div>

      {error && <ErrorBanner message={error} onRetry={() => void loadProjects()} />}

      {/* Create Project Inline Form */}
      {showNewProject && (
        <form onSubmit={handleCreateProject} className="glass-panel p-3 flex items-center gap-2 flex-wrap">
          <input
            type="text"
            value={newProjectName}
            onChange={(e) => setNewProjectName(e.target.value)}
            placeholder="Project name..."
            className="px-3 py-1.5 rounded-lg text-xs flex-1 min-w-[180px]"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-primary)',
            }}
            required
          />
          <input
            type="text"
            value={newProjectDesc}
            onChange={(e) => setNewProjectDesc(e.target.value)}
            placeholder="Description (optional)"
            className="px-3 py-1.5 rounded-lg text-xs flex-1 min-w-[200px]"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-primary)',
            }}
          />
          <button
            type="submit"
            disabled={creatingProject}
            className="px-3 py-1.5 rounded-lg text-xs font-medium"
            style={{ background: 'var(--accent-indigo)', color: '#fff', border: 'none', cursor: 'pointer' }}
          >
            {creatingProject ? 'Creating...' : 'Create'}
          </button>
          <button
            type="button"
            onClick={() => setShowNewProject(false)}
            className="p-1.5 rounded-lg"
            style={{ background: 'transparent', border: 'none', color: 'var(--text-muted)', cursor: 'pointer' }}
          >
            <X size={14} />
          </button>
        </form>
      )}

      {/* Create Task Inline Form */}
      {showNewTask && activeProjectId && (
        <form onSubmit={handleCreateTask} className="glass-panel p-3 flex items-center gap-2 flex-wrap">
          <input
            type="text"
            value={newTaskTitle}
            onChange={(e) => setNewTaskTitle(e.target.value)}
            placeholder="Task title..."
            className="px-3 py-1.5 rounded-lg text-xs flex-1 min-w-[200px]"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-primary)',
            }}
            required
          />
          <select
            value={newTaskStatus}
            onChange={(e) => setNewTaskStatus(e.target.value as TaskStatus)}
            className="px-2.5 py-1.5 rounded-lg text-xs"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-primary)',
            }}
          >
            {columns.map((c) => (
              <option key={c.id} value={c.id}>
                {c.label}
              </option>
            ))}
          </select>
          <select
            value={newTaskPriority}
            onChange={(e) => setNewTaskPriority(e.target.value as TaskPriority)}
            className="px-2.5 py-1.5 rounded-lg text-xs"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-primary)',
            }}
          >
            <option value="low">Low</option>
            <option value="medium">Medium</option>
            <option value="high">High</option>
            <option value="critical">Critical</option>
          </select>
          <button
            type="submit"
            disabled={creatingTask}
            className="px-3 py-1.5 rounded-lg text-xs font-medium"
            style={{ background: 'var(--accent-indigo)', color: '#fff', border: 'none', cursor: 'pointer' }}
          >
            {creatingTask ? 'Adding...' : 'Add Task'}
          </button>
          <button
            type="button"
            onClick={() => setShowNewTask(false)}
            className="p-1.5 rounded-lg"
            style={{ background: 'transparent', border: 'none', color: 'var(--text-muted)', cursor: 'pointer' }}
          >
            <X size={14} />
          </button>
        </form>
      )}

      {/* Board Content */}
      {loading || loadingTasks ? (
        <LoadingState label="Loading projects & tasks..." />
      ) : projects.length === 0 ? (
        <div className="flex-1 glass-panel">
          <EmptyState
            title="No projects yet"
            description="Create your first project to track tasks across columns."
            icon={<FolderKanban size={18} />}
            action={
              <button
                onClick={() => setShowNewProject(true)}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium"
                style={{ background: 'var(--accent-indigo)', color: '#fff', border: 'none', cursor: 'pointer' }}
              >
                <Plus size={12} /> Create Project
              </button>
            }
          />
        </div>
      ) : (
        <div className="flex-1 flex gap-3 overflow-x-auto pb-2" style={{ minHeight: 0 }}>
          {columns.map((col) => {
            const colTasks = tasks.filter((t) => t.status === col.id)
            return (
              <div key={col.id} className="flex-shrink-0 w-64 flex flex-col">
                <div className="flex items-center justify-between px-2 py-2 mb-2">
                  <div className="flex items-center gap-2">
                    <div className="w-2 h-2 rounded-full" style={{ background: col.color }} />
                    <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
                      {col.label}
                    </span>
                    <span
                      className="text-[10px] px-1.5 py-0.5 rounded-full"
                      style={{ background: 'var(--bg-active)', color: 'var(--text-ghost)' }}
                    >
                      {colTasks.length}
                    </span>
                  </div>
                  <button
                    onClick={() => {
                      setNewTaskStatus(col.id)
                      setShowNewTask(true)
                    }}
                    style={{
                      background: 'transparent',
                      border: 'none',
                      cursor: 'pointer',
                      color: 'var(--text-ghost)',
                    }}
                    title={`Add task to ${col.label}`}
                  >
                    <Plus size={14} />
                  </button>
                </div>

                <div className="flex-1 flex flex-col gap-1.5 overflow-y-auto">
                  {colTasks.map((task, i) => (
                    <motion.div
                      key={task.id}
                      className="glass-panel p-3 group"
                      initial={{ opacity: 0, y: 5 }}
                      animate={{ opacity: 1, y: 0 }}
                      transition={{ delay: i * 0.03 }}
                    >
                      <div className="flex items-center justify-between gap-1.5 mb-1.5">
                        <div className="flex items-center gap-1.5">
                          <div
                            className="w-1.5 h-1.5 rounded-full"
                            style={{ background: priorityColors[task.priority] || 'var(--text-ghost)' }}
                          />
                          <span
                            className="text-[9px] uppercase tracking-wider"
                            style={{ color: priorityColors[task.priority] || 'var(--text-ghost)' }}
                          >
                            {task.priority}
                          </span>
                        </div>
                        <div className="flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
                          <button
                            onClick={() => void handleAdvanceStatus(task)}
                            title="Move to next column"
                            style={{
                              background: 'transparent',
                              border: 'none',
                              color: 'var(--text-muted)',
                              cursor: 'pointer',
                            }}
                          >
                            <ArrowRight size={11} />
                          </button>
                        </div>
                      </div>

                      <p className="text-xs font-medium mb-2" style={{ color: 'var(--text-primary)' }}>
                        {task.title}
                      </p>

                      {task.labels?.length > 0 && (
                        <div className="flex items-center flex-wrap gap-1 mb-2">
                          {task.labels.map((label) => (
                            <span
                              key={label}
                              className="text-[9px] px-1.5 py-0.5 rounded"
                              style={{ background: 'var(--bg-hover)', color: 'var(--text-ghost)' }}
                            >
                              {label}
                            </span>
                          ))}
                        </div>
                      )}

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
      )}
    </div>
  )
}
