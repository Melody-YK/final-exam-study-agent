import {
  Background,
  Controls,
  PanOnScrollMode,
  ReactFlow,
  useNodesState,
  useReactFlow,
  type Edge,
  type Node,
  type Viewport,
} from '@xyflow/react'
import { Focus, Maximize2 } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'

import type { KnowledgeGraphNodeKind } from './knowledgeGraphApi'

import '@xyflow/react/dist/style.css'

export type FlowNodeData = {
  label: ReactNode
  kind: KnowledgeGraphNodeKind | 'cluster'
} & Record<string, unknown>
export type GraphFlowNode = Node<FlowNodeData>
export type GraphFlowEdge = Edge
export type CanvasApi = {
  centerOn: (nodeId: string) => void
  fit: () => void
  captureViewport: () => Viewport
  restoreViewport: (viewport: Viewport) => void
}

export function GraphCanvas({
  nodes: initialNodes,
  edges,
  onApiReady,
  onSelectEdge,
  onSelectNode,
  onOpenNode,
  focusNodeId,
}: {
  nodes: GraphFlowNode[]
  edges: GraphFlowEdge[]
  onApiReady?: (api: CanvasApi) => void
  onSelectEdge: (edgeId: string) => void
  onSelectNode: (nodeId: string) => void
  onOpenNode?: (nodeId: string) => void
  focusNodeId?: string
}) {
  const [nodes, setNodes, onNodesChange] = useNodesState(initialNodes)
  const [compact, setCompact] = useState(
    () => typeof window.matchMedia === 'function' && window.matchMedia('(max-width: 860px)').matches,
  )
  const { fitView, getViewport, setViewport } = useReactFlow<GraphFlowNode, GraphFlowEdge>()
  const positions = useRef(new Map<string, GraphFlowNode['position']>())
  const previousLayoutByNode = useRef(new Map<string, string>())
  const previousNodeSignature = useRef('')
  const nodeSignature = initialNodes.map((node) => node.id).join('\u001f')
  const focusTarget = focusNodeId ?? initialNodes.find((node) => node.data.kind === 'concept')?.id
  const fitCurrent = (duration = 240) =>
    void fitView({
      duration,
      ...(focusTarget ? { nodes: [{ id: focusTarget }] } : {}),
      padding: 0.5,
      minZoom: 1,
      maxZoom: 1.15,
    })

  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return
    const query = window.matchMedia('(max-width: 860px)')
    const update = () => setCompact(query.matches)
    query.addEventListener('change', update)
    return () => query.removeEventListener('change', update)
  }, [])

  useEffect(() => {
    setNodes((currentNodes) => {
      const currentById = new Map(currentNodes.map((node) => [node.id, node]))
      currentNodes.forEach((node) => positions.current.set(node.id, node.position))
      return initialNodes.map((node) => {
        const layoutPosition = `${node.position.x}\u001f${node.position.y}`
        const previousLayoutPosition = previousLayoutByNode.current.get(node.id)
        previousLayoutByNode.current.set(node.id, layoutPosition)
        if (previousLayoutPosition !== undefined && previousLayoutPosition !== layoutPosition) {
          return { ...node, position: node.position }
        }
        return {
          ...node,
          position: currentById.get(node.id)?.position ?? positions.current.get(node.id) ?? node.position,
        }
      })
    })
  }, [initialNodes, setNodes])

  useEffect(() => {
    onApiReady?.({
      centerOn: (nodeId) => void fitView({ duration: 240, nodes: [{ id: nodeId }], padding: 0.6, maxZoom: 1.15 }),
      fit: () => void fitView({ duration: 240, padding: 0.18 }),
      captureViewport: getViewport,
      restoreViewport: (viewport) => void setViewport(viewport),
    })
  }, [fitView, getViewport, onApiReady, setViewport])

  useEffect(() => {
    if (previousNodeSignature.current === nodeSignature) return
    previousNodeSignature.current = nodeSignature
    const frame = requestAnimationFrame(() => {
      if (compact) {
        void fitView({
          duration: 240,
          ...(focusTarget ? { nodes: [{ id: focusTarget }] } : {}),
          padding: 0.5,
          minZoom: 1,
          maxZoom: 1.15,
        })
      } else {
        void fitView({ duration: 240, padding: 0.18 })
      }
    })
    return () => cancelAnimationFrame(frame)
  }, [compact, fitView, focusTarget, nodeSignature])

  return (
    <div className="knowledge-graph-canvas">
      <button
        aria-label={compact ? '适配当前概念' : '适配概念地图视图'}
        className="knowledge-graph-fit"
        onClick={() => {
          if (compact) fitCurrent()
          else void fitView({ duration: 240, padding: 0.18 })
        }}
        title={compact ? '适配当前概念' : '适配视图'}
        type="button"
      >
        <Focus aria-hidden="true" size={17} />
      </button>
      {compact ? (
        <button
          aria-label="查看完整图谱"
          className="knowledge-graph-fit knowledge-graph-fit--all"
          onClick={() => void fitView({ duration: 240, padding: 0.18 })}
          title="查看完整图谱，标签可能缩小"
          type="button"
        >
          <Maximize2 aria-hidden="true" size={17} />
        </button>
      ) : null}
      <ReactFlow<GraphFlowNode, GraphFlowEdge>
        aria-label="课程概念地图画布"
        deleteKeyCode={null}
        edges={edges}
        fitView={!compact}
        fitViewOptions={{ padding: 0.18 }}
        maxZoom={1.8}
        minZoom={0.28}
        nodes={nodes}
        nodesConnectable={false}
        onEdgeClick={(_, edge) => onSelectEdge(edge.id)}
        onNodeClick={(_, node) => {
          if (node.data.kind === 'cluster') return
          onSelectNode(node.id)
        }}
        onNodeDoubleClick={(_, node) => {
          if (node.data.kind === 'cluster') return
          onOpenNode?.(node.id)
        }}
        onNodesChange={onNodesChange}
        panOnScroll
        panOnScrollMode={PanOnScrollMode.Free}
        panOnScrollSpeed={0.9}
        zoomOnPinch
        zoomOnScroll={false}
      >
        <Background color="#d7ddd8" gap={22} size={1} />
        <Controls position="bottom-left" showInteractive={false} />
      </ReactFlow>
    </div>
  )
}
