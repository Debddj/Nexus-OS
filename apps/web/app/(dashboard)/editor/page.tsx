'use client'

import dynamic from 'next/dynamic'
import { useState } from 'react'
import { motion } from 'framer-motion'
import { Code2, FileText, FolderTree, ChevronRight, ChevronDown, File } from 'lucide-react'
import { cn } from '@/lib/utils'

const MonacoEditor = dynamic(
  () => import('@monaco-editor/react').then((m) => m.default),
  { ssr: false, loading: () => <div className="flex-1 shimmer" /> }
)

const sampleCode = `// ═══════════════════════════════════════════════════════
// NEXUS OS — Central Brain Orchestrator
// ═══════════════════════════════════════════════════════

import { StateGraph, MemorySaver } from "@langchain/langgraph";
import { ChatOpenAI } from "@langchain/openai";

interface BrainState {
  messages: Message[];
  context: Context;
  plan: Plan | null;
  selectedModel: string;
  selectedAgent: string;
}

const brain = new StateGraph<BrainState>({
  channels: {
    messages: { value: (a, b) => [...a, ...b] },
    context: { value: (_, b) => b },
    plan: { value: (_, b) => b },
    selectedModel: { value: (_, b) => b },
    selectedAgent: { value: (_, b) => b },
  },
})
  .addNode("retrieve_context", retrieveContext)
  .addNode("plan", createPlan)
  .addNode("route", routeToAgent)
  .addNode("execute", executeAgent)
  .addNode("store_memory", storeMemory)
  .addEdge("__start__", "retrieve_context")
  .addEdge("retrieve_context", "plan")
  .addEdge("plan", "route")
  .addEdge("route", "execute")
  .addEdge("execute", "store_memory")
  .addEdge("store_memory", "__end__");

export const compiledBrain = brain.compile({
  checkpointer: new MemorySaver(),
});
`

const fileTree = [
  { name: 'apps', type: 'folder', children: [
    { name: 'web', type: 'folder', children: [
      { name: 'app', type: 'folder', children: [
        { name: 'page.tsx', type: 'file', lang: 'typescript' },
        { name: 'layout.tsx', type: 'file', lang: 'typescript' },
        { name: 'globals.css', type: 'file', lang: 'css' },
      ]},
      { name: 'components', type: 'folder', children: [] },
      { name: 'stores', type: 'folder', children: [] },
    ]},
    { name: 'api', type: 'folder', children: [
      { name: 'app', type: 'folder', children: [
        { name: 'main.py', type: 'file', lang: 'python' },
        { name: 'config.py', type: 'file', lang: 'python' },
      ]},
    ]},
  ]},
  { name: 'infrastructure', type: 'folder', children: [] },
  { name: 'package.json', type: 'file', lang: 'json' },
]

function FileTreeItem({ item, depth = 0 }: { item: any; depth?: number }) {
  const [isOpen, setIsOpen] = useState(depth < 2)
  const isFolder = item.type === 'folder'

  return (
    <div>
      <div
        className="flex items-center gap-1 py-0.5 px-1 rounded cursor-pointer hover:bg-white/[0.03] text-xs"
        style={{ paddingLeft: `${depth * 12 + 4}px`, color: 'var(--text-secondary)' }}
        onClick={() => isFolder && setIsOpen(!isOpen)}
      >
        {isFolder ? (
          isOpen ? <ChevronDown size={12} /> : <ChevronRight size={12} />
        ) : (
          <File size={12} style={{ color: 'var(--text-ghost)' }} />
        )}
        <span className={cn(isFolder && 'font-medium')}>{item.name}</span>
      </div>
      {isFolder && isOpen && item.children?.map((child: any, i: number) => (
        <FileTreeItem key={i} item={child} depth={depth + 1} />
      ))}
    </div>
  )
}

export default function EditorPage() {
  return (
    <div className="h-full flex gap-0.5">
      {/* File tree */}
      <div className="w-56 glass-panel p-2 overflow-y-auto"
           style={{ borderRadius: 'var(--radius-lg) 0 0 var(--radius-lg)' }}>
        <div className="flex items-center gap-2 px-2 py-1.5 mb-2"
             style={{ borderBottom: '1px solid var(--border-subtle)' }}>
          <FolderTree size={14} style={{ color: 'var(--text-muted)' }} />
          <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>Explorer</span>
        </div>
        {fileTree.map((item, i) => (
          <FileTreeItem key={i} item={item} />
        ))}
      </div>

      {/* Editor */}
      <div className="flex-1 glass-panel overflow-hidden flex flex-col"
           style={{ borderRadius: '0 var(--radius-lg) var(--radius-lg) 0' }}>
        {/* Editor tab */}
        <div className="flex items-center px-2 h-9"
             style={{ borderBottom: '1px solid var(--border-subtle)' }}>
          <div className="flex items-center gap-2 px-3 py-1 rounded-t text-xs"
               style={{ background: 'var(--bg-active)', color: 'var(--text-primary)' }}>
            <Code2 size={12} style={{ color: 'var(--accent-indigo)' }} />
            brain.ts
          </div>
        </div>

        {/* Monaco */}
        <div className="flex-1">
          <MonacoEditor
            height="100%"
            defaultLanguage="typescript"
            defaultValue={sampleCode}
            theme="vs-dark"
            options={{
              minimap: { enabled: true, scale: 1 },
              fontSize: 13,
              fontFamily: "'JetBrains Mono', 'Fira Code', monospace",
              fontLigatures: true,
              lineHeight: 22,
              padding: { top: 12 },
              scrollbar: { verticalScrollbarSize: 6, horizontalScrollbarSize: 6 },
              renderLineHighlight: 'gutter',
              cursorBlinking: 'smooth',
              cursorSmoothCaretAnimation: 'on',
              smoothScrolling: true,
              bracketPairColorization: { enabled: true },
              guides: { bracketPairs: true },
            }}
          />
        </div>
      </div>
    </div>
  )
}
