'use client'

import { useCallback, useEffect, useState } from 'react'
import {
  Background,
  Controls,
  MiniMap,
  ReactFlow,
  addEdge,
  useEdgesState,
  useNodesState,
  type Connection,
  type Edge,
  type Node,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { Pause, Play, Plus, RefreshCw, RotateCcw, Save } from 'lucide-react'
import { api, isApiError } from '@/services/api'

interface WorkflowNodeData extends Record<string, unknown> {
  label: string
  nodeType: string
  agentId?: string
  toolId?: string
  condition?: string
  approvalRequired?: boolean
  maxRetries?: number
}

const INITIAL_NODES: Node<WorkflowNodeData>[] = [
  {
    id: 'requirement_analysis',
    position: { x: 40, y: 120 },
    data: { label: 'Requirement Analysis', nodeType: 'agent', agentId: 'product_manager', maxRetries: 2 },
  },
  {
    id: 'architecture',
    position: { x: 260, y: 120 },
    data: { label: 'Architecture & ADRs', nodeType: 'agent', agentId: 'architect', maxRetries: 2 },
  },
  {
    id: 'approval_gate',
    position: { x: 480, y: 120 },
    data: { label: 'Human Approval Gate', nodeType: 'approval', approvalRequired: true, maxRetries: 0 },
  },
  {
    id: 'development',
    position: { x: 700, y: 120 },
    data: { label: 'Development & QA', nodeType: 'tool', toolId: 'terminal', maxRetries: 2 },
  },
]

const INITIAL_EDGES: Edge[] = [
  { id: 'e1', source: 'requirement_analysis', target: 'architecture' },
  { id: 'e2', source: 'architecture', target: 'approval_gate' },
  { id: 'e3', source: 'approval_gate', target: 'development' },
]

export function WorkflowEditor() {
  const [nodes, setNodes, onNodesChange] = useNodesState<Node<WorkflowNodeData>>(INITIAL_NODES)
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>(INITIAL_EDGES)
  const [workflowName, setWorkflowName] = useState('Software Delivery Pipeline')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [executions, setExecutions] = useState<Record<string, unknown>[]>([])
  const [message, setMessage] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const selectedNode = nodes.find((n) => n.id === selectedId) ?? null

  const refreshExecutions = useCallback(async () => {
    try {
      const list = await api.workflows.listExecutions(15)
      setExecutions(list)
    } catch (err) {
      setMessage(isApiError(err) ? err.detail : 'Failed to load workflow history')
    }
  }, [])

  useEffect(() => {
    void refreshExecutions()
  }, [refreshExecutions])

  const onConnect = useCallback(
    (conn: Connection) => setEdges((eds) => addEdge(conn, eds)),
    [setEdges]
  )

  const addNode = (nodeType: 'agent' | 'tool' | 'condition' | 'approval') => {
    const id = `${nodeType}_${Date.now().toString(36)}`
    const labelMap = {
      agent: 'Agent Step',
      tool: 'Tool Operation',
      condition: 'Condition Check',
      approval: 'Approval Gate',
    }
    setNodes((nds) => [
      ...nds,
      {
        id,
        position: { x: 100 + (nds.length % 4) * 180, y: 260 },
        data: {
          label: labelMap[nodeType],
          nodeType,
          approvalRequired: nodeType === 'approval',
          maxRetries: nodeType === 'approval' ? 0 : 2,
        },
      },
    ])
    setSelectedId(id)
  }

  const updateSelected = (patch: Partial<WorkflowNodeData>) => {
    if (!selectedId) return
    setNodes((nds) =>
      nds.map((n) => (n.id === selectedId ? { ...n, data: { ...n.data, ...patch } } : n))
    )
  }

  const handleSave = async () => {
    setBusy(true)
    setMessage(null)
    try {
      await api.workflows.saveDefinition({
        name: workflowName.trim() || 'Untitled Workflow',
        category: 'long_running',
        trigger_type: 'one_time',
        nodes: nodes.map((n) => ({
          node_id: n.id,
          node_type: n.data.nodeType,
          label: n.data.label,
          agent_id: n.data.agentId ?? null,
          tool_id: n.data.toolId ?? null,
          condition: n.data.condition ?? null,
          approval_required: Boolean(n.data.approvalRequired),
          max_retries: Number(n.data.maxRetries ?? 2),
          position: n.position,
        })),
        edges: edges.map((e) => ({
          edge_id: e.id,
          source: e.source,
          target: e.target,
          label: typeof e.label === 'string' ? e.label : null,
        })),
      })
      setMessage('Saved workflow definition.')
    } catch (err) {
      setMessage(isApiError(err) ? err.detail : 'Failed to save workflow')
    } finally {
      setBusy(false)
    }
  }

  const handleRun = async () => {
    setBusy(true)
    setMessage(null)
    try {
      const stages = nodes.map((n) => n.id)
      const approvalStages = nodes.filter((n) => n.data.approvalRequired).map((n) => n.id)
      const rec = await api.workflows.startExecution({
        workflow_type: workflowName.trim() || 'custom_workflow',
        category: 'long_running',
        stages,
        approval_stages: approvalStages,
      })
      setMessage(`Started execution ${String(rec.execution_id ?? '')} (${String(rec.status ?? '')}).`)
      await refreshExecutions()
    } catch (err) {
      setMessage(isApiError(err) ? err.detail : 'Failed to run workflow')
    } finally {
      setBusy(false)
    }
  }

  const handleRecover = async () => {
    setBusy(true)
    try {
      const recovered = await api.workflows.recoverInterrupted()
      setMessage(`Recovered ${recovered.length} interrupted workflow(s).`)
      await refreshExecutions()
    } catch (err) {
      setMessage(isApiError(err) ? err.detail : 'Recovery failed')
    } finally {
      setBusy(false)
    }
  }

  const handleAction = async (id: string, action: 'pause' | 'approve' | 'resume') => {
    try {
      if (action === 'pause') await api.workflows.pauseExecution(id)
      else if (action === 'approve') await api.workflows.resumeExecution(id, { approved: true })
      else await api.workflows.resumeExecution(id)
      await refreshExecutions()
    } catch (err) {
      setMessage(isApiError(err) ? err.detail : `Action ${action} failed`)
    }
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="glass-panel p-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <input
            value={workflowName}
            onChange={(e) => setWorkflowName(e.target.value)}
            className="px-2.5 py-1.5 rounded-md text-xs font-medium"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-primary)',
            }}
          />
          {(['agent', 'tool', 'condition', 'approval'] as const).map((t) => (
            <button
              key={t}
              onClick={() => addNode(t)}
              className="flex items-center gap-1 px-2.5 py-1.5 rounded-md text-xs"
              style={{
                background: 'var(--bg-hover)',
                border: '1px solid var(--border-default)',
                color: 'var(--text-secondary)',
              }}
            >
              <Plus size={12} /> {t}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={() => void handleSave()}
            disabled={busy}
            className="flex items-center gap-1 px-3 py-1.5 rounded-md text-xs font-medium"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-primary)',
            }}
          >
            <Save size={12} /> Save
          </button>
          <button
            onClick={() => void handleRun()}
            disabled={busy}
            className="flex items-center gap-1 px-3 py-1.5 rounded-md text-xs font-medium"
            style={{
              background: 'var(--accent-indigo)',
              color: '#fff',
            }}
          >
            <Play size={12} /> Run
          </button>
          <button
            onClick={() => void handleRecover()}
            disabled={busy}
            className="flex items-center gap-1 px-3 py-1.5 rounded-md text-xs"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-secondary)',
            }}
          >
            <RotateCcw size={12} /> Recover
          </button>
        </div>
      </div>

      {message && (
        <div className="text-xs px-3 py-1.5 rounded-md glass-panel" style={{ color: 'var(--text-secondary)' }}>
          {message}
        </div>
      )}

      <div className="grid grid-cols-12 gap-3">
        <div className="col-span-9 glass-panel overflow-hidden" style={{ height: 380 }}>
          <ReactFlow
            nodes={nodes}
            edges={edges}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onConnect={onConnect}
            onNodeClick={(_e, node) => setSelectedId(node.id)}
            fitView
          >
            <MiniMap />
            <Controls />
            <Background />
          </ReactFlow>
        </div>

        <div className="col-span-3 glass-panel p-3 flex flex-col gap-2 text-xs">
          <p className="font-medium" style={{ color: 'var(--text-primary)' }}>
            Node settings
          </p>
          {selectedNode ? (
            <>
              <label className="flex flex-col gap-1">
                <span style={{ color: 'var(--text-ghost)' }}>Label</span>
                <input
                  value={selectedNode.data.label}
                  onChange={(e) => updateSelected({ label: e.target.value })}
                  className="px-2 py-1 rounded border text-xs"
                  style={{
                    background: 'var(--bg-hover)',
                    borderColor: 'var(--border-default)',
                    color: 'var(--text-primary)',
                  }}
                />
              </label>
              <label className="flex flex-col gap-1">
                <span style={{ color: 'var(--text-ghost)' }}>Agent ID</span>
                <input
                  value={selectedNode.data.agentId ?? ''}
                  onChange={(e) => updateSelected({ agentId: e.target.value })}
                  placeholder="e.g. backend_engineer"
                  className="px-2 py-1 rounded border text-xs"
                  style={{
                    background: 'var(--bg-hover)',
                    borderColor: 'var(--border-default)',
                    color: 'var(--text-primary)',
                  }}
                />
              </label>
              <label className="flex flex-col gap-1">
                <span style={{ color: 'var(--text-ghost)' }}>Tool ID</span>
                <input
                  value={selectedNode.data.toolId ?? ''}
                  onChange={(e) => updateSelected({ toolId: e.target.value })}
                  placeholder="e.g. terminal"
                  className="px-2 py-1 rounded border text-xs"
                  style={{
                    background: 'var(--bg-hover)',
                    borderColor: 'var(--border-default)',
                    color: 'var(--text-primary)',
                  }}
                />
              </label>
              <label className="flex flex-col gap-1">
                <span style={{ color: 'var(--text-ghost)' }}>Condition</span>
                <input
                  value={selectedNode.data.condition ?? ''}
                  onChange={(e) => updateSelected({ condition: e.target.value })}
                  placeholder="optional expression"
                  className="px-2 py-1 rounded border text-xs"
                  style={{
                    background: 'var(--bg-hover)',
                    borderColor: 'var(--border-default)',
                    color: 'var(--text-primary)',
                  }}
                />
              </label>
              <label className="flex flex-col gap-1">
                <span style={{ color: 'var(--text-ghost)' }}>Max retries</span>
                <input
                  type="number"
                  min={0}
                  max={10}
                  value={selectedNode.data.maxRetries ?? 2}
                  onChange={(e) => updateSelected({ maxRetries: Number(e.target.value) })}
                  className="px-2 py-1 rounded border text-xs tabular-nums"
                  style={{
                    background: 'var(--bg-hover)',
                    borderColor: 'var(--border-default)',
                    color: 'var(--text-primary)',
                  }}
                />
              </label>
              <label className="flex items-center gap-2 pt-1">
                <input
                  type="checkbox"
                  checked={Boolean(selectedNode.data.approvalRequired)}
                  onChange={(e) => updateSelected({ approvalRequired: e.target.checked })}
                />
                <span style={{ color: 'var(--text-secondary)' }}>Approval gate</span>
              </label>
            </>
          ) : (
            <p style={{ color: 'var(--text-ghost)' }}>Select a node on the canvas to edit.</p>
          )}
        </div>
      </div>

      <div className="glass-panel p-3 flex flex-col gap-2">
        <div className="flex items-center justify-between">
          <p className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
            Durable execution history
          </p>
          <button
            onClick={() => void refreshExecutions()}
            className="flex items-center gap-1 text-[11px]"
            style={{ color: 'var(--text-secondary)' }}
          >
            <RefreshCw size={11} /> Refresh
          </button>
        </div>
        {executions.length === 0 ? (
          <p className="text-xs" style={{ color: 'var(--text-ghost)' }}>
            No durable workflow executions recorded yet.
          </p>
        ) : (
          <div className="flex flex-col gap-1.5">
            {executions.map((ex) => {
              const id = String(ex.execution_id ?? '')
              const st = String(ex.status ?? '')
              const stage = String(ex.current_stage ?? '')
              const pct = Number(ex.progress_pct ?? 0)
              return (
                <div
                  key={id}
                  className="flex items-center justify-between px-2.5 py-2 rounded-md text-xs"
                  style={{ background: 'var(--bg-hover)', border: '1px solid var(--border-default)' }}
                >
                  <div className="flex items-center gap-3">
                    <span className="font-mono text-[11px]" style={{ color: 'var(--text-primary)' }}>
                      {id}
                    </span>
                    <span style={{ color: 'var(--text-secondary)' }}>{String(ex.workflow_type ?? '')}</span>
                    <span className="text-[11px]" style={{ color: 'var(--text-ghost)' }}>
                      stage: {stage}
                    </span>
                    <span className="tabular-nums text-[11px]" style={{ color: 'var(--text-ghost)' }}>
                      {pct}%
                    </span>
                    <span className="text-[11px] font-medium" style={{ color: 'var(--text-primary)' }}>
                      {st}
                    </span>
                  </div>
                  <div className="flex items-center gap-1.5">
                    {st === 'running' && (
                      <button onClick={() => void handleAction(id, 'pause')} className="px-2 py-0.5 rounded border text-[11px]">
                        <Pause size={10} />
                      </button>
                    )}
                    {st === 'paused_approval' && (
                      <button
                        onClick={() => void handleAction(id, 'approve')}
                        className="px-2 py-0.5 rounded text-[11px]"
                        style={{ background: 'var(--accent-indigo)', color: '#fff' }}
                      >
                        Approve
                      </button>
                    )}
                    {(st === 'paused_manual' || st === 'paused_error' || st === 'paused_shutdown') && (
                      <button
                        onClick={() => void handleAction(id, 'resume')}
                        className="px-2 py-0.5 rounded border text-[11px]"
                      >
                        Resume
                      </button>
                    )}
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </div>
    </div>
  )
}
