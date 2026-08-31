import {
  Background,
  Controls,
  MarkerType,
  PanOnScrollMode,
  ReactFlow,
  ReactFlowProvider,
  useNodesState,
  useReactFlow,
  type Edge,
  type Node,
} from '@xyflow/react'
import { useMutation, useQuery } from '@tanstack/react-query'
import {
  BookOpen,
  Eye,
  FileSearch,
  Focus,
  GraduationCap,
  Hash,
  LoaderCircle,
  MessageSquarePlus,
  Network,
  Search,
  X,
} from 'lucide-react'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useNavigate } from 'react-router'

import { studyApi } from '../../api/client'
import type { LearningUnit, QueryConceptContext, SourcePreview } from '../../api/types'
import { useWorkspace } from '../../app/WorkspaceContext'
import { ErrorNotice } from '../../components/ui/ErrorNotice'
import { PageHeader } from '../../components/ui/PageHeader'
import { StatusBadge } from '../../components/ui/StatusBadge'
import { SourceViewer } from '../source-viewer/SourceViewer'
import { formatSourceLocator } from '../source-viewer/sourceLocator'
import {
  knowledgeGraphApi,
  type KnowledgeGraphEdge,
  type KnowledgeGraphEdgeKind,
  type KnowledgeGraphNode,
  type KnowledgeGraphNodeKind,
  type KnowledgeGraphOccurrence,
  type KnowledgeGraphResponse,
} from './knowledgeGraphApi'

import '@xyflow/react/dist/style.css'
import './knowledge-graph.css'

type FlowNodeData = {
  label: ReactNode
  kind: KnowledgeGraphNodeKind
} & Record<string, unknown>
type GraphFlowNode = Node<FlowNodeData>
type GraphFlowEdge = Edge
type GraphNodeFilter = 'all' | 'concept' | 'document'

type GraphRelationship = {
  description: string
  edge: KnowledgeGraphEdge
  evidence: string[]
  neighbor: KnowledgeGraphNode
}

const nodeKindLabels: Record<KnowledgeGraphNodeKind, string> = {
  course: '课程',
  document: '资料',
  concept: '概念',
}

const relationshipLegend: Array<{
  kind: KnowledgeGraphEdgeKind
  label: string
}> = [
  { kind: 'contains', label: '课程包含资料' },
  { kind: 'mentions', label: '资料包含概念（出现次数）' },
  { kind: 'co_occurs', label: '概念共同出现（内容片段数）' },
]

const graphNodeFilterLabels: Record<GraphNodeFilter, string> = {
  all: '全部节点',
  concept: '概念',
  document: '资料',
}

const masteryLabels: Record<LearningUnit['mastery_level'], string> = {
  new: '未开始',
  learning: '学习中',
  review: '待复习',
  mastered: '已掌握',
}

const learningPracticeLabels: Record<NonNullable<LearningUnit['practice_status']>, string> = {
  ready: '可练习',
  low_confidence: '低置信度 · 可尝试',
  insufficient_evidence: '资料不足',
  stale: '来源失效',
}

// Exported for direct semantic contract tests; this module remains the feature boundary.
// eslint-disable-next-line react-refresh/only-export-components
export function describeGraphRelationship(
  edge: KnowledgeGraphEdge,
  nodesById: ReadonlyMap<string, KnowledgeGraphNode>,
  selectedNodeId?: string,
): string | null {
  const source = nodesById.get(edge.source)
  const target = nodesById.get(edge.target)
  if (!source || !target) return null

  if (edge.kind === 'contains') {
    return `${source.label}包含资料“${target.label}”。`
  }
  if (edge.kind === 'mentions') {
    return `资料“${source.label}”包含概念“${target.label}”${edge.weight} 次。`
  }

  const [first, second] = selectedNodeId === target.id ? [target, source] : [source, target]
  return `概念“${first.label}”和“${second.label}”共同出现在 ${edge.weight} 个内容片段中。`
}

function normalizeGraphText(value: string): string {
  return value
    .normalize('NFKC')
    .toLocaleLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, '')
}

function graphSourceKey(source: { chunk_id: string; document_id: string; revision_id: string }): string {
  return [source.document_id, source.revision_id, source.chunk_id].join('\u001f')
}

function canStartLearning(unit: LearningUnit): boolean {
  return unit.status === 'available' && (unit.practice_status === 'ready' || unit.practice_status === 'low_confidence')
}

function relationshipEvidence(edge: KnowledgeGraphEdge, nodesById: ReadonlyMap<string, KnowledgeGraphNode>): string[] {
  const source = nodesById.get(edge.source)
  const target = nodesById.get(edge.target)
  if (!source || !target) return []

  if (edge.kind === 'mentions') {
    const document = source.kind === 'document' ? source : target.kind === 'document' ? target : null
    const concept = source.kind === 'concept' ? source : target.kind === 'concept' ? target : null
    if (!document || !concept || !document.document_id) return []
    return uniqueEvidence(
      (concept.occurrences ?? [])
        .filter((occurrence) => occurrence.document_id === document.document_id)
        .sort((left, right) => left.page_ordinal - right.page_ordinal || left.chunk_ordinal - right.chunk_ordinal)
        .map((occurrence) => occurrence.excerpt),
    )
  }

  if (edge.kind !== 'co_occurs' || source.kind !== 'concept' || target.kind !== 'concept') {
    return []
  }

  const targetOccurrences = new Map(
    (target.occurrences ?? []).map((occurrence) => [occurrence.chunk_id, occurrence.excerpt]),
  )
  return uniqueEvidence(
    (source.occurrences ?? [])
      .filter((occurrence) => targetOccurrences.has(occurrence.chunk_id))
      .sort((left, right) => left.page_ordinal - right.page_ordinal || left.chunk_ordinal - right.chunk_ordinal)
      .map((occurrence) => occurrence.excerpt),
  )
}

function uniqueEvidence(excerpts: string[]): string[] {
  return [...new Set(excerpts.filter((excerpt) => excerpt.trim()))].slice(0, 2)
}

function learningUnitsForConcept(node: KnowledgeGraphNode | undefined, units: LearningUnit[]): LearningUnit[] {
  if (!node || node.kind !== 'concept') return []
  const normalizedLabel = normalizeGraphText(node.label)
  const occurrenceKeys = new Set((node.occurrences ?? []).map(graphSourceKey))
  return units
    .filter((unit) => {
      if (unit.kind !== 'concept') return false
      const normalizedUnitLabel = normalizeGraphText(unit.label)
      const labelMatches =
        normalizedLabel === normalizedUnitLabel ||
        normalizedLabel.includes(normalizedUnitLabel) ||
        normalizedUnitLabel.includes(normalizedLabel)
      const sourceMatches = unit.sources?.some((source) => occurrenceKeys.has(graphSourceKey(source))) ?? false
      return labelMatches || sourceMatches
    })
    .sort((left, right) => {
      const leftExact = normalizeGraphText(left.label) === normalizedLabel ? 0 : 1
      const rightExact = normalizeGraphText(right.label) === normalizedLabel ? 0 : 1
      return leftExact - rightExact || left.label.localeCompare(right.label, 'zh-CN')
    })
    .slice(0, 3)
}

function conceptQuestion(label: string): string {
  const prefix = '根据当前课程资料，概括“'
  const suffix = '”在课程内容中的含义，并说明它与直接关联概念的联系。'
  const availableLabelLength = 2000 - prefix.length - suffix.length
  return `${prefix}${label.trim().slice(0, availableLabelLength)}${suffix}`
}

function conceptContext(node: KnowledgeGraphNode): QueryConceptContext | undefined {
  if (node.kind !== 'concept') return undefined
  const seen = new Set<string>()
  const anchors = [...(node.occurrences ?? [])]
    .toSorted(
      (left, right) =>
        right.count - left.count || left.page_ordinal - right.page_ordinal || left.chunk_ordinal - right.chunk_ordinal,
    )
    .filter((occurrence) => {
      if (seen.has(occurrence.chunk_id)) return false
      seen.add(occurrence.chunk_id)
      return true
    })
    .slice(0, 4)
    .map((occurrence) => ({
      document_id: occurrence.document_id,
      revision_id: occurrence.revision_id,
      chunk_id: occurrence.chunk_id,
    }))
  return anchors.length > 0 ? { label: node.label, anchors } : undefined
}

export function KnowledgeGraphPage() {
  const { courseId } = useWorkspace()
  const graphQuery = useQuery({
    queryKey: ['knowledge-graph', courseId],
    queryFn: ({ signal }) => knowledgeGraphApi.getCourseKnowledgeGraph(courseId, signal),
    retry: false,
  })
  const graph = graphQuery.data
  const conceptCount = graph?.nodes.filter((node) => node.kind === 'concept').length ?? 0

  return (
    <div className="page page--knowledge-graph">
      <PageHeader
        kicker="概念脉络"
        meta={graph ? `${graph.included_document_count} 份资料 · ${conceptCount} 个高频概念` : '当前课程资料'}
        title="课程概念地图"
      />
      {graphQuery.isLoading ? (
        <section className="knowledge-graph-state loading-state" aria-live="polite">
          <LoaderCircle aria-hidden="true" className="spin" size={20} />
          <span>加载概念地图</span>
        </section>
      ) : graphQuery.isError ? (
        <ErrorNotice error={graphQuery.error} onRetry={() => void graphQuery.refetch()} title="概念地图不可用" />
      ) : graph && conceptCount === 0 ? (
        <section className="knowledge-graph-state">
          <FileSearch aria-hidden="true" size={25} />
          <h3>暂无高频概念</h3>
          <p>{graph.active_document_count === 0 ? '当前课程没有已就绪资料。' : '当前资料中的概念频次不足。'}</p>
        </section>
      ) : graph ? (
        <KnowledgeGraphViewer key={`${graph.course_id}:${graph.source_chunk_count}`} graph={graph} />
      ) : null}
    </div>
  )
}

interface KnowledgeGraphViewerProps {
  graph: KnowledgeGraphResponse
  readOnly?: boolean
}

export function KnowledgeGraphViewer({ graph, readOnly = false }: KnowledgeGraphViewerProps) {
  const [selectedNodeId, setSelectedNodeId] = useState(graph.nodes[0]?.id ?? null)
  const [viewMode, setViewMode] = useState<'all' | 'related'>('all')
  const [nodeFilter, setNodeFilter] = useState<GraphNodeFilter>('all')
  const [searchQuery, setSearchQuery] = useState('')
  const navigate = useNavigate()
  const [preview, setPreview] = useState<SourcePreview | null>(null)
  const searchSelectionContextRef = useRef('')
  const learningUnitsQuery = useQuery({
    queryKey: ['knowledge-graph-learning-units', graph.course_id],
    queryFn: () => studyApi.listLearningUnits(graph.course_id),
    enabled: !readOnly,
    retry: false,
  })
  const previewMutation = useMutation({
    mutationFn: (occurrence: KnowledgeGraphOccurrence) =>
      studyApi.getKnowledgeGraphSourcePreview(graph.course_id, occurrence.revision_id, occurrence.chunk_id),
    onSuccess: setPreview,
  })
  const layout = useMemo(() => buildFlowGraph(graph), [graph])
  const nodesById = useMemo(() => new Map(graph.nodes.map((node) => [node.id, node])), [graph.nodes])
  const searchMatches = useMemo(() => {
    const normalizedQuery = normalizeGraphText(searchQuery)
    if (!normalizedQuery) return []
    return graph.nodes
      .filter(
        (node) =>
          (nodeFilter === 'all' || node.kind === nodeFilter) &&
          normalizeGraphText(node.label).includes(normalizedQuery),
      )
      .sort((left, right) => {
        const leftExact = normalizeGraphText(left.label) === normalizedQuery ? 0 : 1
        const rightExact = normalizeGraphText(right.label) === normalizedQuery ? 0 : 1
        return leftExact - rightExact || left.label.localeCompare(right.label, 'zh-CN')
      })
      .slice(0, 20)
  }, [graph.nodes, nodeFilter, searchQuery])
  const filteredNodes = useMemo(
    () => graph.nodes.filter((node) => nodeFilter === 'all' || node.kind === nodeFilter),
    [graph.nodes, nodeFilter],
  )
  const normalizedSearchQuery = normalizeGraphText(searchQuery)
  const selectedNodeCandidate = graph.nodes.find((node) => node.id === selectedNodeId)
  const selectedNode = normalizedSearchQuery
    ? searchMatches.length > 0
      ? (selectedNodeCandidate ?? searchMatches[0])
      : undefined
    : selectedNodeCandidate && filteredNodes.some((node) => node.id === selectedNodeCandidate.id)
      ? selectedNodeCandidate
      : filteredNodes[0]
  const selectedLearningUnits = useMemo(
    () => learningUnitsForConcept(selectedNode, learningUnitsQuery.data ?? []),
    [learningUnitsQuery.data, selectedNode],
  )

  useEffect(() => {
    const searchContext = `${normalizedSearchQuery}\u001f${nodeFilter}`
    if (!normalizedSearchQuery) {
      searchSelectionContextRef.current = ''
      return
    }
    if (searchSelectionContextRef.current === searchContext) return
    searchSelectionContextRef.current = searchContext
    setSelectedNodeId(searchMatches[0]?.id ?? null)
  }, [nodeFilter, normalizedSearchQuery, searchMatches])

  const visibleGraph = useMemo(() => {
    const visibleNodeIds = new Set<string>(graph.nodes.map((node) => node.id))
    if (normalizedSearchQuery) {
      const matchingNodeIds = new Set(searchMatches.map((node) => node.id))
      const contextualNodeIds = new Set(matchingNodeIds)
      for (const edge of graph.edges) {
        if (matchingNodeIds.has(edge.source) || matchingNodeIds.has(edge.target)) {
          contextualNodeIds.add(edge.source)
          contextualNodeIds.add(edge.target)
        }
      }
      visibleNodeIds.clear()
      contextualNodeIds.forEach((nodeId) => visibleNodeIds.add(nodeId))
    }

    if (nodeFilter !== 'all') {
      for (const node of graph.nodes) {
        if (node.kind !== nodeFilter) visibleNodeIds.delete(node.id)
      }
    }

    if (viewMode === 'related' && selectedNode) {
      const relatedNodeIds = new Set([selectedNode.id])
      for (const edge of graph.edges) {
        if (edge.source === selectedNode.id || edge.target === selectedNode.id) {
          relatedNodeIds.add(edge.source)
          relatedNodeIds.add(edge.target)
        }
      }
      for (const nodeId of [...visibleNodeIds]) {
        if (!relatedNodeIds.has(nodeId)) visibleNodeIds.delete(nodeId)
      }
    }

    const relatedEdgeIds =
      viewMode === 'related' && selectedNode
        ? new Set(
            graph.edges
              .filter((edge) => edge.source === selectedNode.id || edge.target === selectedNode.id)
              .map((edge) => edge.id),
          )
        : null
    const responseEdges = graph.edges.filter(
      (edge) =>
        visibleNodeIds.has(edge.source) &&
        visibleNodeIds.has(edge.target) &&
        (relatedEdgeIds === null || relatedEdgeIds.has(edge.id)),
    )
    return {
      edges: layout.edges.filter(
        (edge) =>
          visibleNodeIds.has(edge.source) &&
          visibleNodeIds.has(edge.target) &&
          (relatedEdgeIds === null || relatedEdgeIds.has(edge.id)),
      ),
      nodes: layout.nodes.filter((node) => visibleNodeIds.has(node.id)),
      responseEdges,
    }
  }, [graph.edges, graph.nodes, layout, nodeFilter, normalizedSearchQuery, searchMatches, selectedNode, viewMode])
  const selectedRelationships = useMemo(
    () =>
      selectedNode
        ? visibleGraph.responseEdges
            .filter((edge) => edge.source === selectedNode.id || edge.target === selectedNode.id)
            .map((edge) => {
              const neighborId = edge.source === selectedNode.id ? edge.target : edge.source
              const neighbor = nodesById.get(neighborId)
              const description = describeGraphRelationship(edge, nodesById, selectedNode.id)
              return neighbor && description
                ? {
                    description,
                    edge,
                    evidence:
                      selectedNode.kind === 'concept' && edge.kind === 'mentions'
                        ? []
                        : relationshipEvidence(edge, nodesById),
                    neighbor,
                  }
                : null
            })
            .filter((relationship): relationship is GraphRelationship => relationship !== null)
        : [],
    [nodesById, selectedNode, visibleGraph.responseEdges],
  )

  return (
    <>
      <section className="knowledge-graph-toolbar" aria-label="概念地图控制">
        <div className="knowledge-graph-summary" aria-label="概念地图摘要">
          <div>
            <BookOpen aria-hidden="true" size={17} />
            <span>资料</span>
            <strong>
              {graph.included_document_count}/{graph.active_document_count}
            </strong>
          </div>
          <div>
            <Hash aria-hidden="true" size={17} />
            <span>概念</span>
            <strong>{graph.nodes.filter((node) => node.kind === 'concept').length}</strong>
          </div>
          <div>
            <Network aria-hidden="true" size={17} />
            <span>关系</span>
            <strong>{graph.edges.length}</strong>
          </div>
          <div>
            <span>内容片段</span>
            <strong>{graph.source_chunk_count}</strong>
          </div>
          {graph.truncated ? <StatusBadge tone="warning">已聚焦核心概念</StatusBadge> : null}
        </div>
        <div className="knowledge-graph-explorer" aria-label="搜索和筛选">
          <label className="knowledge-graph-search">
            <Search aria-hidden="true" size={16} />
            <input
              aria-label="搜索概念或资料"
              onChange={(event) => setSearchQuery(event.target.value)}
              placeholder="搜索概念或资料"
              type="search"
              value={searchQuery}
            />
            {searchQuery ? (
              <button aria-label="清除搜索" onClick={() => setSearchQuery('')} title="清除搜索" type="button">
                <X aria-hidden="true" size={15} />
              </button>
            ) : null}
          </label>
          <div aria-label="节点类型筛选" className="knowledge-graph-node-filter" role="group">
            {(Object.keys(graphNodeFilterLabels) as GraphNodeFilter[]).map((filter) => (
              <button
                aria-pressed={nodeFilter === filter}
                className={nodeFilter === filter ? 'is-active' : undefined}
                key={filter}
                onClick={() => {
                  setNodeFilter(filter)
                  const currentNode = graph.nodes.find((node) => node.id === selectedNodeId)
                  const nextNode =
                    filter === 'all'
                      ? (currentNode ?? graph.nodes[0])
                      : currentNode?.kind === filter
                        ? currentNode
                        : graph.nodes.find((node) => node.kind === filter)
                  setSelectedNodeId(nextNode?.id ?? null)
                }}
                type="button"
              >
                {graphNodeFilterLabels[filter]}
              </button>
            ))}
          </div>
        </div>
        {searchQuery.trim() ? (
          <div className="knowledge-graph-search-results" aria-label="搜索结果">
            <div className="knowledge-graph-search-results__header">
              <strong>搜索结果</strong>
              <span>{searchMatches.length > 0 ? `显示 ${searchMatches.length} 个节点` : '没有匹配的节点'}</span>
            </div>
            {searchMatches.length > 0 ? (
              <ul>
                {searchMatches.map((node) => (
                  <li key={node.id}>
                    <button
                      aria-label={`定位${nodeKindLabels[node.kind]}：${node.label}`}
                      className={selectedNode?.id === node.id ? 'is-active' : undefined}
                      onClick={() => setSelectedNodeId(node.id)}
                      type="button"
                    >
                      <span>{nodeKindLabels[node.kind]}</span>
                      <strong>{node.label}</strong>
                      <small>
                        {node.kind === 'concept'
                          ? `${node.frequency ?? 0} 次出现`
                          : node.kind === 'document'
                            ? `${node.page_count ?? 0} 页`
                            : '课程根节点'}
                      </small>
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <p>试试概念名称或资料文件名。</p>
            )}
          </div>
        ) : null}
        <div className="knowledge-graph-toolbar__row">
          <ul aria-label="关系图例" className="knowledge-graph-legend">
            {relationshipLegend.map((item) => (
              <li key={item.kind}>
                <span aria-hidden="true" className={`knowledge-graph-legend__line is-${item.kind}`} />
                <span>{item.label}</span>
              </li>
            ))}
          </ul>
          <div aria-label="显示范围" className="knowledge-graph-view-mode" role="group">
            <button
              aria-pressed={viewMode === 'all'}
              className={viewMode === 'all' ? 'is-active' : undefined}
              onClick={() => setViewMode('all')}
              type="button"
            >
              全部
            </button>
            <button
              aria-pressed={viewMode === 'related'}
              className={viewMode === 'related' ? 'is-active' : undefined}
              onClick={() => setViewMode('related')}
              type="button"
            >
              仅看关联
            </button>
          </div>
        </div>
      </section>
      <section className="knowledge-graph-workspace" aria-label="概念地图工作区">
        <ReactFlowProvider>
          <GraphCanvas
            edges={visibleGraph.edges}
            nodes={visibleGraph.nodes}
            onSelectEdge={(edgeId) => {
              const edge = graph.edges.find((candidate) => candidate.id === edgeId)
              if (edge) setSelectedNodeId(edge.source)
            }}
            onSelectNode={setSelectedNodeId}
            viewMode={viewMode}
          />
        </ReactFlowProvider>
        {selectedNode ? (
          <NodeDetails
            node={selectedNode}
            learningUnits={selectedLearningUnits}
            learningUnitsError={learningUnitsQuery.isError}
            learningUnitsLoading={learningUnitsQuery.isLoading}
            onAskConcept={
              readOnly
                ? undefined
                : () => {
                    const context = conceptContext(selectedNode)
                    navigate('/qa', {
                      state: {
                        suggestedQuestion: conceptQuestion(selectedNode.label),
                        startNewConversation: true,
                        ...(context ? { conceptContext: context } : {}),
                      },
                    })
                  }
            }
            onFocusNode={() => setViewMode('related')}
            onOpenOccurrence={readOnly ? undefined : (occurrence) => previewMutation.mutate(occurrence)}
            onSelectRelationship={(relationship) => setSelectedNodeId(relationship.neighbor.id)}
            onStartLearning={
              readOnly
                ? undefined
                : () => {
                    if (selectedNode.kind !== 'concept') return
                    navigate('/learning', {
                      state: {
                        knowledgePointTexts: [selectedNode.label],
                        noteId: `knowledge-graph:${graph.course_id}:${selectedNode.id}`,
                        noteTitle: `概念：${selectedNode.label}`,
                        sourceKeys: (selectedNode.occurrences ?? []).map(graphSourceKey),
                      },
                    })
                  }
            }
            previewError={previewMutation.error}
            previewErrorChunkId={previewMutation.isError ? previewMutation.variables?.chunk_id : undefined}
            previewLoadingChunkId={previewMutation.isPending ? previewMutation.variables?.chunk_id : undefined}
            relationships={selectedRelationships}
          />
        ) : null}
      </section>
      {readOnly ? null : <SourceViewer onClose={() => setPreview(null)} source={preview} />}
    </>
  )
}

function GraphCanvas({
  nodes: initialNodes,
  edges,
  onSelectEdge,
  onSelectNode,
  viewMode,
}: {
  nodes: GraphFlowNode[]
  edges: GraphFlowEdge[]
  onSelectEdge: (edgeId: string) => void
  onSelectNode: (nodeId: string) => void
  viewMode: 'all' | 'related'
}) {
  const [nodes, setNodes, onNodesChange] = useNodesState(initialNodes)
  const { fitView } = useReactFlow<GraphFlowNode, GraphFlowEdge>()
  const positions = useRef(new Map<string, GraphFlowNode['position']>())
  const previousViewMode = useRef(viewMode)

  useEffect(() => {
    setNodes((currentNodes) => {
      const currentById = new Map(currentNodes.map((node) => [node.id, node]))
      currentNodes.forEach((node) => positions.current.set(node.id, node.position))
      return initialNodes.map((node) => ({
        ...node,
        position: currentById.get(node.id)?.position ?? positions.current.get(node.id) ?? node.position,
      }))
    })
  }, [initialNodes, setNodes])

  useEffect(() => {
    if (previousViewMode.current === viewMode) return
    previousViewMode.current = viewMode
    const frame = requestAnimationFrame(() => {
      void fitView({ duration: 240, padding: 0.18 })
    })
    return () => cancelAnimationFrame(frame)
  }, [fitView, viewMode])

  return (
    <div className="knowledge-graph-canvas">
      <button
        aria-label="适配概念地图视图"
        className="knowledge-graph-fit"
        onClick={() => void fitView({ duration: 240, padding: 0.18 })}
        title="适配视图"
        type="button"
      >
        <Focus aria-hidden="true" size={17} />
      </button>
      <ReactFlow<GraphFlowNode, GraphFlowEdge>
        aria-label="课程概念地图画布"
        deleteKeyCode={null}
        edges={edges}
        fitView
        fitViewOptions={{ padding: 0.18 }}
        maxZoom={1.8}
        minZoom={0.28}
        nodes={nodes}
        nodesConnectable={false}
        onEdgeClick={(_, edge) => onSelectEdge(edge.id)}
        onNodeClick={(_, node) => onSelectNode(node.id)}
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

function NodeDetails({
  node,
  learningUnits,
  learningUnitsError,
  learningUnitsLoading,
  onAskConcept,
  onFocusNode,
  onOpenOccurrence,
  onSelectRelationship,
  onStartLearning,
  previewError,
  previewErrorChunkId,
  previewLoadingChunkId,
  relationships,
}: {
  node: KnowledgeGraphNode
  learningUnits: LearningUnit[]
  learningUnitsError: boolean
  learningUnitsLoading: boolean
  onAskConcept?: () => void
  onFocusNode: () => void
  onOpenOccurrence?: (occurrence: KnowledgeGraphOccurrence) => void
  onSelectRelationship: (relationship: GraphRelationship) => void
  onStartLearning?: () => void
  previewError: unknown
  previewErrorChunkId?: string
  previewLoadingChunkId?: string
  relationships: GraphRelationship[]
}) {
  return (
    <aside className="knowledge-graph-details" aria-label="节点详情">
      <header>
        <span>{nodeKindLabels[node.kind]}</span>
        <h3>{node.label}</h3>
      </header>
      <div className="knowledge-graph-details__actions">
        {node.kind === 'concept' && onAskConcept ? (
          <button className="button button--primary button--small" onClick={onAskConcept} type="button">
            <MessageSquarePlus aria-hidden="true" size={15} />
            围绕此概念提问
          </button>
        ) : null}
        <button className="button button--small knowledge-graph-details__focus" onClick={onFocusNode} type="button">
          <Focus aria-hidden="true" size={15} />
          仅看此节点关联
        </button>
      </div>
      {node.kind === 'course' ? (
        <p className="knowledge-graph-details__muted">当前课程中已就绪的资料与高频概念。</p>
      ) : node.kind === 'document' ? (
        <dl className="knowledge-graph-facts">
          <div>
            <dt>页数</dt>
            <dd>{node.page_count ?? '未知'}</dd>
          </div>
        </dl>
      ) : (
        <>
          <dl className="knowledge-graph-concept-facts">
            <div>
              <dt>出现次数</dt>
              <dd>{node.frequency}</dd>
            </div>
            <div>
              <dt>资料数</dt>
              <dd>{node.document_count}</dd>
            </div>
            <div>
              <dt>片段数</dt>
              <dd>{node.occurrence_count}</dd>
            </div>
          </dl>
        </>
      )}
      {node.kind === 'concept' ? (
        <section className="knowledge-graph-learning-status">
          <h4>学习状态</h4>
          {learningUnitsLoading ? (
            <p className="knowledge-graph-details__muted">正在读取学习状态。</p>
          ) : learningUnitsError ? (
            <p className="knowledge-graph-details__muted">学习状态暂时不可用。</p>
          ) : learningUnits.length > 0 ? (
            <ul>
              {learningUnits.map((unit) => (
                <li key={unit.id}>
                  <div>
                    <strong>{unit.label}</strong>
                    <span>
                      {masteryLabels[unit.mastery_level]} ·{' '}
                      {unit.practice_status
                        ? learningPracticeLabels[unit.practice_status]
                        : unit.status === 'available'
                          ? '可练习'
                          : '来源失效'}
                    </span>
                  </div>
                  {onStartLearning && canStartLearning(unit) ? (
                    <button
                      aria-label={`开始练习：${unit.label}`}
                      className="button button--small"
                      onClick={onStartLearning}
                      type="button"
                    >
                      <GraduationCap aria-hidden="true" size={14} />
                      开始练习
                    </button>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : (
            <p className="knowledge-graph-details__muted">尚未匹配到同名学习单元。</p>
          )}
        </section>
      ) : null}
      <section className="knowledge-graph-relationships">
        <h4>直接关系</h4>
        {relationships.length > 0 ? (
          <ul aria-label="当前节点关系">
            {relationships.map((relationship) => (
              <li key={relationship.edge.id}>
                <button
                  aria-label={`查看关系证据：${relationship.description}`}
                  className="knowledge-graph-relationship-button"
                  onClick={() => onSelectRelationship(relationship)}
                  type="button"
                >
                  <span className={`knowledge-graph-relationship-kind is-${relationship.edge.kind}`}>
                    {relationship.edge.kind === 'contains'
                      ? '包含'
                      : relationship.edge.kind === 'mentions'
                        ? '提及'
                        : '共同出现'}
                  </span>
                  <span>{relationship.description}</span>
                </button>
                {relationship.evidence.length > 0 ? (
                  <div className="knowledge-graph-relationship-evidence">
                    {relationship.evidence.map((excerpt) => (
                      <p key={excerpt}>{excerpt}</p>
                    ))}
                  </div>
                ) : relationship.edge.kind === 'co_occurs' ? (
                  <small>依据共同内容片段计数，暂未保留可展开的原文片段。</small>
                ) : null}
              </li>
            ))}
          </ul>
        ) : (
          <p className="knowledge-graph-details__muted">当前显示范围内没有直接关系。</p>
        )}
      </section>
      {node.kind === 'concept' ? (
        <div className="knowledge-graph-occurrences">
          <h4>来源位置</h4>
          <ol>
            {(node.occurrences ?? []).map((occurrence) => (
              <li key={`${occurrence.chunk_id}:${occurrence.chunk_ordinal}`}>
                <div>
                  <strong>{occurrence.document_name}</strong>
                  <span>
                    {formatSourceLocator(
                      { kind: occurrence.locator_kind, ordinal: occurrence.page_ordinal },
                      occurrence.section_path,
                    )}{' '}
                    · 第 {occurrence.chunk_ordinal} 个内容片段 · 出现 {occurrence.count} 次
                  </span>
                </div>
                <p>{occurrence.excerpt}</p>
                {onOpenOccurrence ? (
                  <button
                    className="button button--small knowledge-graph-occurrence-open"
                    disabled={previewLoadingChunkId !== undefined}
                    onClick={() => onOpenOccurrence(occurrence)}
                    type="button"
                  >
                    {previewLoadingChunkId === occurrence.chunk_id ? (
                      <LoaderCircle aria-hidden="true" className="spin" size={14} />
                    ) : (
                      <Eye aria-hidden="true" size={14} />
                    )}
                    查看原文
                  </button>
                ) : null}
                {onOpenOccurrence && previewError && previewErrorChunkId === occurrence.chunk_id ? (
                  <ErrorNotice error={previewError} title="原文不可用" />
                ) : null}
              </li>
            ))}
          </ol>
          {node.occurrences_truncated ? (
            <p className="knowledge-graph-details__muted">仅显示前 12 个来源位置。</p>
          ) : null}
        </div>
      ) : null}
    </aside>
  )
}

function buildFlowGraph(graph: KnowledgeGraphResponse): {
  nodes: GraphFlowNode[]
  edges: GraphFlowEdge[]
} {
  const documents = graph.nodes.filter((node) => node.kind === 'document')
  const concepts = graph.nodes.filter((node) => node.kind === 'concept')
  const course = graph.nodes.find((node) => node.kind === 'course')
  const graphWidth = 690
  const documentColumns = Math.min(3, Math.max(1, documents.length))
  const documentRows = Math.ceil(documents.length / documentColumns)
  const conceptColumns = Math.min(3, Math.max(1, concepts.length))
  const conceptStartY = 150 + documentRows * 104 + 44
  const nodes: GraphFlowNode[] = []

  if (course) {
    nodes.push(toFlowNode(course, { x: (graphWidth - 190) / 2, y: 10 }))
  }
  documents.forEach((node, index) => {
    nodes.push(toFlowNode(node, gridPosition(index, documents.length, documentColumns, graphWidth, 150, 104)))
  })
  concepts.forEach((node, index) => {
    nodes.push(toFlowNode(node, gridPosition(index, concepts.length, conceptColumns, graphWidth, conceptStartY, 94)))
  })
  return { nodes, edges: graph.edges.map(toFlowEdge) }
}

function gridPosition(
  index: number,
  total: number,
  columns: number,
  graphWidth: number,
  startY: number,
  rowGap: number,
): { x: number; y: number } {
  const row = Math.floor(index / columns)
  const column = index % columns
  const rowStart = row * columns
  const rowItems = Math.min(columns, total - rowStart)
  const columnGap = 210
  const rowWidth = (rowItems - 1) * columnGap
  return {
    x: graphWidth / 2 - rowWidth / 2 - 88 + column * columnGap,
    y: startY + row * rowGap,
  }
}

function toFlowNode(node: KnowledgeGraphNode, position: { x: number; y: number }): GraphFlowNode {
  const meta =
    node.kind === 'concept'
      ? `${node.frequency ?? 0} 次`
      : node.kind === 'document'
        ? `${node.page_count ?? 0} 页`
        : '课程根节点'
  return {
    id: node.id,
    position,
    ariaLabel: `查看${nodeKindLabels[node.kind]}：${node.label}`,
    className: `knowledge-node knowledge-node--${node.kind}`,
    data: {
      kind: node.kind,
      label: (
        <span className="knowledge-node__content">
          <strong>{node.label}</strong>
          <small>{meta}</small>
        </span>
      ),
    },
  }
}

function toFlowEdge(edge: KnowledgeGraphEdge): GraphFlowEdge {
  const color = edge.kind === 'contains' ? '#527965' : edge.kind === 'mentions' ? '#4777a4' : '#a06d17'
  return {
    id: edge.id,
    source: edge.source,
    target: edge.target,
    type: edge.kind === 'co_occurs' ? 'straight' : 'smoothstep',
    label: edge.kind === 'co_occurs' ? String(edge.weight) : undefined,
    ...(edge.kind === 'co_occurs' ? {} : { markerEnd: { type: MarkerType.ArrowClosed, color } }),
    style: {
      stroke: color,
      strokeDasharray: edge.kind === 'co_occurs' ? '5 4' : undefined,
      strokeWidth: Math.min(3, 1 + Math.log2(edge.weight + 1) * 0.45),
    },
    labelStyle: { fill: '#725016', fontSize: 11, fontWeight: 700 },
    labelBgStyle: { fill: '#fffdf7', fillOpacity: 0.92 },
  }
}
