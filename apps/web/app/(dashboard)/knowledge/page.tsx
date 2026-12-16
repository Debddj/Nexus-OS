'use client'

import { useState, useCallback, useMemo } from 'react'
import { motion } from 'framer-motion'
import {
  ReactFlow,
  Controls,
  Background,
  type Node,
  type Edge,
  BackgroundVariant,
  Position,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { GitBranch, Search, Filter, ZoomIn, Maximize2 } from 'lucide-react'

// Generate sample knowledge graph data
function generateSampleGraph(): { nodes: Node[]; edges: Edge[] } {
  const nodeTypes = [
    { id: 'nexus-os', label: 'Nexus OS', type: 'project', color: '#6366f1', x: 400, y: 300 },
    { id: 'frontend', label: 'Frontend', type: 'concept', color: '#22d3ee', x: 200, y: 150 },
    { id: 'backend', label: 'Backend', type: 'concept', color: '#34d399', x: 600, y: 150 },
    { id: 'ai-models', label: 'AI Models', type: 'concept', color: '#a78bfa', x: 400, y: 100 },
    { id: 'memory', label: 'Memory System', type: 'concept', color: '#fbbf24', x: 150, y: 350 },
    { id: 'agents', label: 'Agent Pool', type: 'concept', color: '#fb7185', x: 650, y: 350 },
    { id: 'nextjs', label: 'Next.js', type: 'technology', color: '#22d3ee', x: 50, y: 80 },
    { id: 'fastapi', label: 'FastAPI', type: 'technology', color: '#34d399', x: 750, y: 80 },
    { id: 'neo4j', label: 'Neo4j', type: 'technology', color: '#fbbf24', x: 50, y: 450 },
    { id: 'qdrant', label: 'Qdrant', type: 'technology', color: '#a78bfa', x: 250, y: 480 },
    { id: 'langraph', label: 'LangGraph', type: 'technology', color: '#fb7185', x: 750, y: 450 },
    { id: 'openai', label: 'OpenAI', type: 'model', color: '#10a37f', x: 300, y: 30 },
    { id: 'anthropic', label: 'Anthropic', type: 'model', color: '#d4a574', x: 500, y: 30 },
    { id: 'ollama', label: 'Ollama', type: 'model', color: '#ffffff', x: 400, y: 0 },
    { id: 'ceo-agent', label: 'CEO Agent', type: 'agent', color: '#6366f1', x: 550, y: 450 },
    { id: 'coder-agent', label: 'Coder Agent', type: 'agent', color: '#22d3ee', x: 700, y: 300 },
    { id: 'researcher-agent', label: 'Researcher', type: 'agent', color: '#34d399', x: 800, y: 350 },
  ]

  const nodes: Node[] = nodeTypes.map((n) => ({
    id: n.id,
    position: { x: n.x, y: n.y },
    data: { label: n.label, nodeType: n.type, color: n.color },
    type: 'nexusNode',
    sourcePosition: Position.Right,
    targetPosition: Position.Left,
  }))

  const edges: Edge[] = [
    { id: 'e1', source: 'nexus-os', target: 'frontend', animated: true },
    { id: 'e2', source: 'nexus-os', target: 'backend', animated: true },
    { id: 'e3', source: 'nexus-os', target: 'ai-models' },
    { id: 'e4', source: 'nexus-os', target: 'memory' },
    { id: 'e5', source: 'nexus-os', target: 'agents' },
    { id: 'e6', source: 'frontend', target: 'nextjs' },
    { id: 'e7', source: 'backend', target: 'fastapi' },
    { id: 'e8', source: 'memory', target: 'neo4j' },
    { id: 'e9', source: 'memory', target: 'qdrant' },
    { id: 'e10', source: 'agents', target: 'langraph' },
    { id: 'e11', source: 'ai-models', target: 'openai' },
    { id: 'e12', source: 'ai-models', target: 'anthropic' },
    { id: 'e13', source: 'ai-models', target: 'ollama' },
    { id: 'e14', source: 'agents', target: 'ceo-agent' },
    { id: 'e15', source: 'agents', target: 'coder-agent' },
    { id: 'e16', source: 'agents', target: 'researcher-agent' },
    { id: 'e17', source: 'ceo-agent', target: 'coder-agent', label: 'delegates' },
    { id: 'e18', source: 'ceo-agent', target: 'researcher-agent', label: 'delegates' },
  ].map((e) => ({
    ...e,
    style: { stroke: 'rgba(99,102,241,0.3)', strokeWidth: 1.5 },
    type: 'default',
  }))

  return { nodes, edges }
}

// Custom node component
function NexusNode({ data }: { data: { label: string; nodeType: string; color: string } }) {
  const sizeMap: Record<string, string> = {
    project: '56px',
    concept: '44px',
    technology: '36px',
    model: '36px',
    agent: '40px',
  }

  return (
    <motion.div
      className="flex items-center justify-center rounded-full cursor-pointer"
      style={{
        width: sizeMap[data.nodeType] || '40px',
        height: sizeMap[data.nodeType] || '40px',
        background: `${data.color}15`,
        border: `1.5px solid ${data.color}40`,
        boxShadow: `0 0 20px ${data.color}10`,
      }}
      whileHover={{
        scale: 1.15,
        boxShadow: `0 0 30px ${data.color}30`,
      }}
    >
      <div className="text-center">
        <p className="text-[9px] font-medium leading-tight" style={{ color: data.color }}>
          {data.label}
        </p>
      </div>
    </motion.div>
  )
}

const nodeTypes = { nexusNode: NexusNode }

export default function KnowledgePage() {
  const { nodes, edges } = useMemo(() => generateSampleGraph(), [])

  return (
    <div className="h-full flex flex-col gap-3">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-heading" style={{ color: 'var(--text-primary)' }}>
            Knowledge Graph
          </h1>
          <p className="text-caption mt-0.5">
            {nodes.length} nodes · {edges.length} connections
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs transition-colors"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-secondary)',
              cursor: 'pointer',
            }}
          >
            <Filter size={12} /> Filter
          </button>
          <button
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs transition-colors"
            style={{
              background: 'var(--bg-hover)',
              border: '1px solid var(--border-default)',
              color: 'var(--text-secondary)',
              cursor: 'pointer',
            }}
          >
            <Maximize2 size={12} /> Fullscreen
          </button>
        </div>
      </div>

      {/* Graph Canvas */}
      <div className="flex-1 glass-panel overflow-hidden" style={{ minHeight: 0 }}>
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          fitView
          minZoom={0.1}
          maxZoom={4}
          defaultEdgeOptions={{
            style: { stroke: 'rgba(99,102,241,0.2)', strokeWidth: 1 },
          }}
          proOptions={{ hideAttribution: true }}
        >
          <Background
            variant={BackgroundVariant.Dots}
            gap={24}
            size={1}
            color="rgba(255,255,255,0.03)"
          />
          <Controls
            style={{
              background: 'var(--bg-elevated)',
              border: '1px solid var(--border-default)',
              borderRadius: 'var(--radius-md)',
            }}
          />
        </ReactFlow>
      </div>

      {/* Legend */}
      <div className="flex items-center gap-4 px-2">
        {[
          { label: 'Project', color: '#6366f1' },
          { label: 'Concept', color: '#22d3ee' },
          { label: 'Technology', color: '#34d399' },
          { label: 'Model', color: '#a78bfa' },
          { label: 'Agent', color: '#fb7185' },
        ].map((item) => (
          <div key={item.label} className="flex items-center gap-1.5">
            <div className="w-2 h-2 rounded-full" style={{ background: item.color }} />
            <span className="text-[10px]" style={{ color: 'var(--text-ghost)' }}>{item.label}</span>
          </div>
        ))}
      </div>
    </div>
  )
}
