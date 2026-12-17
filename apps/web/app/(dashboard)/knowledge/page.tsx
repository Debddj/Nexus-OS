'use client'

import { useCallback, useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import {
  Background,
  BackgroundVariant,
  Controls,
  type Edge,
  type Node,
  Position,
  ReactFlow,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { GitBranch, RefreshCw } from 'lucide-react'
import { api, isApiError } from '@/services/api'
import { EmptyState, ErrorBanner, LoadingState } from '@/components/ui/async-state'

const nodeColors: Record<string, string> = {
  project: '#6366f1',
  concept: '#22d3ee',
  technology: '#34d399',
  model: '#a78bfa',
  agent: '#fb7185',
}

function NexusNode({ data }: { data: { label: string; nodeType: string; color: string } }) {
  return (
    <motion.div
      className="flex items-center justify-center rounded-full cursor-pointer px-2"
      style={{
        width: '52px',
        height: '52px',
        background: `${data.color}15`,
        border: `1.5px solid ${data.color}40`,
        boxShadow: `0 0 20px ${data.color}10`,
      }}
      whileHover={{ scale: 1.15 }}
    >
      <p className="text-[9px] font-medium leading-tight text-center truncate" style={{ color: data.color }}>
        {data.label}
      </p>
    </motion.div>
  )
}

const nodeTypes = { nexusNode: NexusNode }

export default function KnowledgePage() {
  const [nodes, setNodes] = useState<Node[]>([])
  const [edges, setEdges] = useState<Edge[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const loadGraph = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const graph = await api.knowledge.getGraph()
      const flowNodes: Node[] = graph.nodes.map((n, index) => ({
        id: n.id,
        position: {
          x: (index % 5) * 160 + 80,
          y: Math.floor(index / 5) * 140 + 60,
        },
        data: {
          label: n.label,
          nodeType: n.type,
          color: nodeColors[n.type] || '#6366f1',
        },
        type: 'nexusNode',
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
      }))
      const flowEdges: Edge[] = graph.edges.map((e) => ({
        id: e.id,
        source: e.source,
        target: e.target,
        label: e.relationship,
        style: { stroke: 'rgba(99,102,241,0.3)', strokeWidth: 1.5 },
      }))
      setNodes(flowNodes)
      setEdges(flowEdges)
    } catch (err) {
      setError(isApiError(err) ? err.detail : 'Failed to load knowledge graph')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadGraph()
  }, [loadGraph])

  return (
    <div className="h-full flex flex-col gap-3">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-heading" style={{ color: 'var(--text-primary)' }}>
            Knowledge Graph
          </h1>
          <p className="text-caption mt-0.5">
            {nodes.length} nodes · {edges.length} connections
          </p>
        </div>
        <button
          onClick={() => void loadGraph()}
          className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs transition-colors"
          style={{
            background: 'var(--bg-hover)',
            border: '1px solid var(--border-default)',
            color: 'var(--text-secondary)',
            cursor: 'pointer',
          }}
        >
          <RefreshCw size={12} /> Refresh
        </button>
      </div>

      {error && <ErrorBanner message={error} onRetry={() => void loadGraph()} />}

      <div className="flex-1 glass-panel overflow-hidden" style={{ minHeight: 0 }}>
        {loading ? (
          <LoadingState label="Loading knowledge graph..." />
        ) : nodes.length === 0 ? (
          <EmptyState
            title="Knowledge graph is empty"
            description="Entities and relationships indexed by Nexus OS will render here."
            icon={<GitBranch size={18} />}
          />
        ) : (
          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            fitView
            minZoom={0.1}
            maxZoom={4}
            proOptions={{ hideAttribution: true }}
          >
            <Background variant={BackgroundVariant.Dots} gap={24} size={1} color="rgba(255,255,255,0.03)" />
            <Controls
              style={{
                background: 'var(--bg-elevated)',
                border: '1px solid var(--border-default)',
                borderRadius: 'var(--radius-md)',
              }}
            />
          </ReactFlow>
        )}
      </div>
    </div>
  )
}
