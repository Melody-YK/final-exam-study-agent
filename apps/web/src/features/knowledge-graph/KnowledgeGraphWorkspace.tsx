import { MarkerType, ReactFlowProvider } from '@xyflow/react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  BookOpen,
  FileSearch,
  Focus,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightOpen,
  Search,
  X,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router'

import { studyApi } from '../../api/client'
import type { KnowledgeDictionaryEvidence, SourcePreview } from '../../api/types'
import { StatusBadge } from '../../components/ui/StatusBadge'
import { SourceViewer } from '../source-viewer/SourceViewer'
import { GraphCanvas, type CanvasApi, type GraphFlowEdge, type GraphFlowNode } from './GraphCanvas'
import { KnowledgeDictionaryBuildPanel } from './KnowledgeDictionaryBuildPanel'
import { KnowledgeDictionaryEntry } from './KnowledgeDictionaryEntry'
import { KnowledgeDictionaryPanel } from './KnowledgeDictionaryPanel'
import {
  KnowledgeDictionaryNotGenerated,
  knowledgeDictionaryApi,
} from './knowledgeDictionaryApi'
import {
  buildDictionaryEntry,
  conceptContext,
  conceptQuestion,
  dictionaryEvidences,
  graphSearchRank,
  graphSourceKey,
  learningUnitsForConcept,
  nodeKindLabels,
  normalizeGraphText,
  relationshipEvidence,
  type DictionaryRelationship,
} from './knowledgeDictionary'
import type {
  KnowledgeGraphEdge,
  KnowledgeGraphEdgeKind,
  KnowledgeGraphNode,
  KnowledgeGraphNodeKind,
  KnowledgeGraphOccurrence,
  KnowledgeGraphResponse,
} from './knowledgeGraphApi'
import {
  CARD_HEIGHT,
  CARD_WIDTH,
  CLUSTER_PADDING,
  COURSE_HEIGHT,
  COURSE_WIDTH,
  buildGraphLayout,
  primaryDocumentByConcept,
  type GraphLayout,
  type LayoutCluster,
  type LayoutNode,
} from './graphLayout'

import './knowledge-graph.css'

type GraphNodeFilter = 'all' | 'concept' | 'document'
type ViewMode = 'graph' | 'dictionary'

const relationshipLegend: Array<{ kind: KnowledgeGraphEdgeKind; label: string }> = [
  { kind: 'contains', label: '课程包含资料' },
  { kind: 'mentions', label: '资料提及概念' },
  { kind: 'co_occurs', label: '概念共同出现' },
]
const nodeLegendOrder: KnowledgeGraphNodeKind[] = ['course', 'document', 'concept']
const graphNodeFilterLabels: Record<GraphNodeFilter, string> = {
  all: '全部节点',
  concept: '概念',
  document: '资料',
}
const edgeShortLabels: Record<KnowledgeGraphEdgeKind, string> = {
  contains: '包含',
  mentions: '提及',
  co_occurs: '共现',
}

// eslint-disable-next-line react-refresh/only-export-components
export function describeGraphRelationship(
  edge: KnowledgeGraphEdge,
  nodesById: ReadonlyMap<string, KnowledgeGraphNode>,
  selectedNodeId?: string,
): string | null {
  const source = nodesById.get(edge.source)
  const target = nodesById.get(edge.target)
  if (!source || !target) return null

  if (edge.kind === 'contains') return `${source.label}包含资料“${target.label}”。`
  if (edge.kind === 'mentions') return `资料“${source.label}”包含概念“${target.label}”${edge.weight} 次。`

  const [first, second] = selectedNodeId === target.id ? [target, source] : [source, target]
  return `概念“${first.label}”和“${second.label}”共同出现在 ${edge.weight} 个内容片段中。`
}

export function KnowledgeGraphViewer({
  graph,
  readOnly = false,
  expansion,
}: {
  graph: KnowledgeGraphResponse
  readOnly?: boolean
  expansion?: {
    expanded: boolean
    loading: boolean
    error?: unknown
    onRetry?: () => void
    onToggle: () => void
  }
}) {
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null)
  const [selectedEvidenceOverride, setSelectedEvidenceKey] = useState<string | undefined>()
  const [focusMode, setFocusMode] = useState<'focus' | 'all'>('focus')
  const [nodeFilter, setNodeFilter] = useState<GraphNodeFilter>('concept')
  const [overviewVisible, setOverviewVisible] = useState(true)
  const [detailsVisible, setDetailsVisible] = useState(true)
  const [searchQuery, setSearchQuery] = useState('')
  const [viewMode, setViewMode] = useState<ViewMode>('graph')
  const [allRelationshipLabels, setAllRelationshipLabels] = useState(false)
  const [preview, setPreview] = useState<SourcePreview | null>(null)
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const canvasApiRef = useRef<CanvasApi | null>(null)
  const savedViewportRef = useRef<ReturnType<CanvasApi['captureViewport']> | null>(null)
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
  const graphLayout = useMemo(() => buildGraphLayout(graph), [graph])
  const layout = useMemo(() => buildFlowGraph(graph, graphLayout), [graph, graphLayout])
  const nodesById = useMemo(() => new Map(graph.nodes.map((node) => [node.id, node])), [graph.nodes])
  const nodeCounts = useMemo(() => {
    const counts: Record<KnowledgeGraphNodeKind, number> = { course: 0, document: 0, concept: 0 }
    for (const node of graph.nodes) counts[node.kind] += 1
    return counts
  }, [graph.nodes])
  const edgeCounts = useMemo(() => {
    const counts: Record<KnowledgeGraphEdgeKind, number> = { contains: 0, mentions: 0, co_occurs: 0 }
    for (const edge of graph.edges) counts[edge.kind] += 1
    return counts
  }, [graph.edges])
  const primaryDocumentIdByConcept = useMemo(() => primaryDocumentByConcept(graph), [graph])
  const normalizedSearchQuery = normalizeGraphText(searchQuery)
  const searchMatches = useMemo(() => {
    if (!normalizedSearchQuery) return []
    return graph.nodes
      .filter(
        (node) =>
          (nodeFilter === 'all' || node.kind === nodeFilter) &&
          graphSearchRank(node, normalizedSearchQuery) < 2,
      )
      .sort((left, right) => {
        const leftExact = graphSearchRank(left, normalizedSearchQuery)
        const rightExact = graphSearchRank(right, normalizedSearchQuery)
        return leftExact - rightExact || left.label.localeCompare(right.label, 'zh-CN')
      })
      .slice(0, 20)
  }, [graph.nodes, nodeFilter, normalizedSearchQuery])
  const filteredNodes = useMemo(
    () => graph.nodes.filter((node) => nodeFilter === 'all' || node.kind === nodeFilter),
    [graph.nodes, nodeFilter],
  )
  const selectedNodeCandidate = graph.nodes.find((node) => node.id === selectedNodeId)
  const selectedNode = normalizedSearchQuery
    ? searchMatches.length > 0
      ? (selectedNodeCandidate ?? searchMatches[0])
      : undefined
    : selectedNodeCandidate && filteredNodes.some((node) => node.id === selectedNodeCandidate.id)
      ? selectedNodeCandidate
      : filteredNodes[0]
  const courseConceptUnits = useMemo(
    () => (learningUnitsQuery.data ?? []).filter((unit) => unit.kind === 'concept'),
    [learningUnitsQuery.data],
  )
  const selectedLearningUnits = useMemo(
    () => learningUnitsForConcept(selectedNode, courseConceptUnits),
    [courseConceptUnits, selectedNode],
  )
  const selectedConceptKey = selectedNode?.kind === 'concept' ? selectedNode.id : undefined
  const [dictionaryVersionView, setDictionaryVersionView] = useState<{
    conceptKey: string
    version?: number
  } | null>(null)
  const selectedDictionaryVersion =
    dictionaryVersionView && dictionaryVersionView.conceptKey === selectedConceptKey
      ? dictionaryVersionView.version
      : undefined
  const dictionaryEntryQuery = useQuery({
    queryKey: [
      'knowledge-dictionary-entry',
      graph.course_id,
      selectedConceptKey,
      selectedDictionaryVersion,
    ],
    queryFn: async ({ signal }) => {
      if (!selectedConceptKey) return null
      try {
        return await knowledgeDictionaryApi.getEntry(graph.course_id, selectedConceptKey, {
          signal,
          version: selectedDictionaryVersion,
        })
      } catch (error) {
        if (error instanceof KnowledgeDictionaryNotGenerated) return null
        throw error
      }
    },
    enabled: !readOnly && selectedConceptKey !== undefined,
    retry: false,
    staleTime: 15_000,
  })
  const dictionaryVersionsQuery = useQuery({
    queryKey: ['knowledge-dictionary-versions', graph.course_id, selectedConceptKey],
    queryFn: ({ signal }) => {
      if (!selectedConceptKey) throw new Error('请先选择一个概念')
      return knowledgeDictionaryApi.listVersions(graph.course_id, selectedConceptKey, { signal })
    },
    enabled: !readOnly && selectedConceptKey !== undefined,
    retry: false,
    staleTime: 15_000,
  })
  const dictionaryJobQuery = useQuery({
    queryKey: ['knowledge-dictionary-job', graph.course_id],
    queryFn: ({ signal }) => knowledgeDictionaryApi.getLatestJob(graph.course_id, { signal }),
    enabled: !readOnly,
    retry: false,
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status === 'pending' || status === 'running' || status === 'retry_wait'
        ? 2_500
        : false
    },
  })
  const dictionaryBuildMutation = useMutation({
    mutationFn: () => {
      if (!selectedConceptKey) throw new Error('请先选择一个概念')
      return knowledgeDictionaryApi.createJob(graph.course_id, [selectedConceptKey])
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ['knowledge-dictionary-job', graph.course_id],
      })
    },
  })

  const syncedDictionaryJobRef = useRef<string | null>(null)
  useEffect(() => {
    const job = dictionaryJobQuery.data
    if (!job || job.completed_count === 0) return
    if (['pending', 'running', 'retry_wait'].includes(job.status)) return
    const syncKey = `${job.id}:${job.status}:${job.completed_count}:${job.failed_count}`
    if (syncedDictionaryJobRef.current === syncKey) return
    syncedDictionaryJobRef.current = syncKey
    void queryClient.invalidateQueries({
      queryKey: ['knowledge-dictionary-entry', graph.course_id, selectedConceptKey],
    })
    void queryClient.invalidateQueries({
      queryKey: ['knowledge-dictionary-versions', graph.course_id, selectedConceptKey],
    })
  }, [dictionaryJobQuery.data, graph.course_id, queryClient, selectedConceptKey])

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

  const selectedEvidenceKey = useMemo(() => {
    const evidences = selectedNode ? dictionaryEvidences(selectedNode) : []
    return evidences.find((evidence) => evidence.key === selectedEvidenceOverride)?.key ?? evidences[0]?.key
  }, [selectedEvidenceOverride, selectedNode])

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
    return {
      edges: layout.edges.filter((edge) => visibleNodeIds.has(edge.source) && visibleNodeIds.has(edge.target)),
      nodes: layout.nodes.filter((node) => visibleNodeIds.has(node.id)),
      responseEdges: graph.edges.filter((edge) => visibleNodeIds.has(edge.source) && visibleNodeIds.has(edge.target)),
    }
  }, [graph.edges, graph.nodes, layout, nodeFilter, normalizedSearchQuery, searchMatches])

  const relatedNodeIds = useMemo(() => {
    if (focusMode !== 'focus' || selectedNodeId === null || !selectedNode) return null
    const ids = new Set<string>([selectedNode.id])
    for (const edge of visibleGraph.responseEdges) {
      if (edge.source === selectedNode.id) ids.add(edge.target)
      else if (edge.target === selectedNode.id) ids.add(edge.source)
    }
    return ids
  }, [focusMode, selectedNode, selectedNodeId, visibleGraph.responseEdges])

  const clusterHeaderNodes = useMemo(() => {
    if (nodeFilter !== 'concept') return []
    const visibleNodeIds = new Set(visibleGraph.nodes.map((node) => node.id))
    return graphLayout.clusters
      .filter((cluster) => cluster.conceptNodeIds.some((conceptNodeId) => visibleNodeIds.has(conceptNodeId)))
      .map(toClusterHeaderNode)
  }, [graphLayout.clusters, nodeFilter, visibleGraph.nodes])

  const canvasNodes = useMemo(() => {
    const base = [...visibleGraph.nodes, ...clusterHeaderNodes]
    if (!relatedNodeIds) return base
    return base.map((node) => ({
      ...node,
      className: `${node.className ?? ''} ${nodeFocusState(node, relatedNodeIds, selectedNode?.id)}`.trim(),
    }))
  }, [clusterHeaderNodes, relatedNodeIds, selectedNode, visibleGraph.nodes])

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
            .filter((relationship): relationship is DictionaryRelationship => relationship !== null)
        : [],
    [nodesById, selectedNode, visibleGraph.responseEdges],
  )

  const selectedPrimaryDocumentLabel = useMemo(() => {
    if (!selectedNode) return undefined
    const documentNodeId = primaryDocumentIdByConcept.get(selectedNode.id)
    return documentNodeId ? nodesById.get(documentNodeId)?.label : undefined
  }, [nodesById, primaryDocumentIdByConcept, selectedNode])

  const entryModel = useMemo(
    () =>
      selectedNode?.kind === 'concept'
        ? buildDictionaryEntry({
            concept: selectedNode,
            primaryDocumentLabel: selectedPrimaryDocumentLabel,
            relationships: selectedRelationships,
            learningUnits: selectedLearningUnits,
          })
        : null,
    [selectedLearningUnits, selectedNode, selectedPrimaryDocumentLabel, selectedRelationships],
  )

  const openDictionaryEvidence = (evidence: KnowledgeDictionaryEvidence) => {
    const occurrence: KnowledgeGraphOccurrence = {
      document_id: evidence.document_id,
      document_name: evidence.document_name,
      revision_id: evidence.revision_id,
      chunk_id: evidence.chunk_id,
      locator_kind: evidence.locator_kind,
      page_ordinal: evidence.page_ordinal,
      section_path: evidence.section_path,
      chunk_ordinal: evidence.chunk_ordinal,
      count: 1,
      excerpt: evidence.quote,
    }
    setSelectedEvidenceKey(graphSourceKey(evidence))
    previewMutation.mutate(occurrence)
  }
  const conceptLabels = useMemo(
    () =>
      new Map(
        graph.nodes
          .filter((node) => node.kind === 'concept')
          .map((node) => [node.id, node.label]),
      ),
    [graph.nodes],
  )

  const canvasEdges = useMemo(() => {
    return visibleGraph.edges.map((edge) => {
      const focusTarget = selectedNodeId === null ? undefined : selectedNode
      const focused = focusTarget ? edge.source === focusTarget.id || edge.target === focusTarget.id : false
      const outgoing = focusTarget ? edge.source === focusTarget.id : false
      const kind = (edge.data as { kind: KnowledgeGraphEdgeKind }).kind
      const className = relatedNodeIds && focusTarget ? (focused ? 'is-focused' : 'is-dimmed') : undefined
      if (allRelationshipLabels || (focused && outgoing)) {
        return { ...edge, className, label: edgeShortLabels[kind] }
      }
      return { ...edge, className }
    })
  }, [allRelationshipLabels, relatedNodeIds, selectedNode, selectedNodeId, visibleGraph.edges])

  useEffect(() => {
    if (viewMode !== 'dictionary') return
    if (window.scrollY > 0) window.scrollTo({ top: 0, behavior: 'auto' })
    const frame = requestAnimationFrame(() => {
      document.getElementById('knowledge-dictionary-title')?.focus({ preventScroll: true })
    })
    return () => cancelAnimationFrame(frame)
  }, [viewMode])

  const handleCanvasApiReady = useCallback((api: CanvasApi) => {
    canvasApiRef.current = api
    const saved = savedViewportRef.current
    if (saved) {
      savedViewportRef.current = null
      requestAnimationFrame(() => api.restoreViewport(saved))
    }
  }, [])

  const openDictionary = (nodeId?: string) => {
    const candidate = nodeId
      ? graph.nodes.find((node) => node.id === nodeId && node.kind === 'concept')
      : selectedNode?.kind === 'concept'
        ? selectedNode
        : graph.nodes.find((node) => node.kind === 'concept')
    if (!candidate) return
    if (canvasApiRef.current) savedViewportRef.current = canvasApiRef.current.captureViewport()
    setSelectedNodeId(candidate.id)
    setViewMode('dictionary')
  }

  const openGraph = () => setViewMode('graph')

  const selectSearchMatch = () => {
    const first = searchMatches[0]
    if (!first) return
    setSelectedNodeId(first.id)
    canvasApiRef.current?.centerOn(first.id)
  }

  const conceptNodes = useMemo(() => graph.nodes.filter((node) => node.kind === 'concept'), [graph.nodes])
  const dictionaryMatches = useMemo(() => {
    if (!normalizedSearchQuery) return conceptNodes
    return conceptNodes.filter((node) => graphSearchRank(node, normalizedSearchQuery) < 2)
  }, [conceptNodes, normalizedSearchQuery])

  return (
    <>
      <div className={`knowledge-graph-view knowledge-graph-view--${viewMode}`}>
        <div className="knowledge-graph-view-switch" role="group" aria-label="知识图谱视图">
          <button
            aria-pressed={viewMode === 'graph'}
            className={viewMode === 'graph' ? 'is-active' : undefined}
            onClick={openGraph}
            type="button"
          >
            <Focus aria-hidden="true" size={14} />
            全景图谱
          </button>
          <button
            aria-pressed={viewMode === 'dictionary'}
            className={viewMode === 'dictionary' ? 'is-active' : undefined}
            onClick={() => openDictionary()}
            type="button"
          >
            <BookOpen aria-hidden="true" size={14} />
            词典条目
          </button>
        </div>

        {viewMode === 'graph' ? (
          <section
            className={`knowledge-graph-workspace${overviewVisible ? '' : ' is-overview-hidden'}${
              detailsVisible ? '' : ' is-details-hidden'
            }`}
            aria-label="概念地图工作区"
          >
            <ReactFlowProvider>
              <GraphCanvas
                edges={canvasEdges}
                focusNodeId={selectedNode?.kind === 'concept' ? selectedNode.id : undefined}
                key={canvasNodes.map((node) => node.id).join('|')}
                nodes={canvasNodes}
                onApiReady={handleCanvasApiReady}
                onOpenNode={readOnly ? undefined : openDictionary}
                onSelectEdge={(edgeId) => {
                  const edge = graph.edges.find((candidate) => candidate.id === edgeId)
                  if (edge) setSelectedNodeId(edge.source)
                }}
                onSelectNode={setSelectedNodeId}
              />
            </ReactFlowProvider>
            {overviewVisible ? (
              <div className="knowledge-graph-panel knowledge-graph-overview" aria-label="概念地图控制">
                <label className="knowledge-graph-search">
                  <Search aria-hidden="true" size={14} />
                  <input
                    aria-label="搜索概念或资料"
                    onChange={(event) => setSearchQuery(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter') selectSearchMatch()
                    }}
                    placeholder="搜索概念或资料"
                    type="search"
                    value={searchQuery}
                  />
                  {searchQuery ? (
                    <button aria-label="清除搜索" onClick={() => setSearchQuery('')} title="清除搜索" type="button">
                      <X aria-hidden="true" size={13} />
                    </button>
                  ) : null}
                </label>
                {searchQuery.trim() ? (
                  <div className="knowledge-graph-search-results" aria-label="搜索结果">
                    <div className="knowledge-graph-search-results__header">
                      <strong>搜索结果</strong>
                      <span>{searchMatches.length > 0 ? `${searchMatches.length} 个节点` : '没有匹配的节点'}</span>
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
                            </button>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p>试试概念名称或资料文件名。</p>
                    )}
                  </div>
                ) : null}
                <dl className="knowledge-graph-summary" aria-label="概念地图摘要">
                  <div>
                    <dt>资料</dt>
                    <dd>
                      {graph.included_document_count}/{graph.active_document_count}
                    </dd>
                  </div>
                  <div>
                    <dt>概念</dt>
                    <dd>{nodeCounts.concept}</dd>
                  </div>
                  <div>
                    <dt>关系</dt>
                    <dd>{graph.edges.length}</dd>
                  </div>
                  <div>
                    <dt>片段</dt>
                    <dd>{graph.source_chunk_count}</dd>
                  </div>
                </dl>
                <div className="knowledge-graph-legend-block">
                  <h4>节点</h4>
                  <ul aria-label="节点图例" className="knowledge-graph-legend">
                    {nodeLegendOrder.map((kind) => (
                      <li key={kind}>
                        <span aria-hidden="true" className={`knowledge-graph-legend__dot is-${kind}`} />
                        <span>{nodeKindLabels[kind]}</span>
                        <strong>{nodeCounts[kind]}</strong>
                      </li>
                    ))}
                  </ul>
                </div>
                <div className="knowledge-graph-legend-block">
                  <h4>关系</h4>
                  <ul aria-label="关系图例" className="knowledge-graph-legend">
                    {relationshipLegend.map((item) => (
                      <li key={item.kind}>
                        <span aria-hidden="true" className={`knowledge-graph-legend__line is-${item.kind}`} />
                        <span>{item.label}</span>
                        <strong>{edgeCounts[item.kind]}</strong>
                      </li>
                    ))}
                  </ul>
                </div>
                <div className="knowledge-graph-filters">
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
                  <div aria-label="聚焦模式" className="knowledge-graph-focus-mode" role="group">
                    <button
                      aria-pressed={focusMode === 'focus'}
                      className={focusMode === 'focus' ? 'is-active' : undefined}
                      onClick={() => setFocusMode('focus')}
                      type="button"
                    >
                      聚焦
                    </button>
                    <button
                      aria-pressed={focusMode === 'all'}
                      className={focusMode === 'all' ? 'is-active' : undefined}
                      onClick={() => setFocusMode('all')}
                      type="button"
                    >
                      全览
                    </button>
                  </div>
                </div>
                <button
                  aria-pressed={allRelationshipLabels}
                  className="button button--small"
                  onClick={() => setAllRelationshipLabels((visible) => !visible)}
                  type="button"
                >
                  {allRelationshipLabels ? '隐藏全部关系标签' : '显示全部关系标签'}
                </button>
                <p className="knowledge-graph-toolbar__hint">
                  实线＝包含与提及，虚线＝共同出现；选中节点会淡化其余节点与边。
                </p>
                {nodeFilter === 'concept' ? (
                  <p className="knowledge-graph-toolbar__hint">资料层已折叠，切换到「资料」或「全部」可展开。</p>
                ) : null}
                {graph.truncated || expansion?.expanded ? (
                  <div className="knowledge-graph-truncation">
                    {graph.truncated ? (
                      <StatusBadge tone="warning">
                        {expansion?.expanded ? '已达接口上限' : '已聚焦核心概念'}
                      </StatusBadge>
                    ) : null}
                    {expansion ? (
                      <button
                        aria-expanded={expansion.expanded}
                        className="button button--small"
                        disabled={expansion.loading}
                        onClick={expansion.onToggle}
                        title={expansion.expanded ? '回到核心概念视图' : '请求更大的概念与关系预算'}
                        type="button"
                      >
                        {expansion.expanded ? '只看核心概念' : '显示更多'}
                      </button>
                    ) : null}
                  </div>
                ) : null}
                {expansion?.error ? (
                  <div className="knowledge-graph-expansion-error" role="alert">
                    <span>完整图谱加载失败，当前保留核心概念图。</span>
                    {expansion.onRetry ? (
                      <button className="button button--small" onClick={expansion.onRetry} type="button">
                        重试完整图谱
                      </button>
                    ) : null}
                  </div>
                ) : null}
              </div>
            ) : null}
            <button
              aria-expanded={overviewVisible}
              aria-label={overviewVisible ? '隐藏控制面板' : '显示控制面板'}
              className="knowledge-graph-panel-toggle knowledge-graph-overview-toggle"
              onClick={() => setOverviewVisible((visible) => !visible)}
              title={overviewVisible ? '隐藏控制面板' : '显示控制面板'}
              type="button"
            >
              {overviewVisible ? (
                <PanelLeftClose aria-hidden="true" size={15} />
              ) : (
                <PanelLeftOpen aria-hidden="true" size={15} />
              )}
            </button>
            {detailsVisible ? null : (
              <button
                aria-label="显示节点详情"
                className="knowledge-graph-panel-toggle knowledge-graph-details-toggle"
                onClick={() => setDetailsVisible(true)}
                title="显示节点详情"
                type="button"
              >
                <PanelRightOpen aria-hidden="true" size={15} />
              </button>
            )}
            {detailsVisible && selectedNode ? (
              <KnowledgeDictionaryPanel
                hasConceptUnits={readOnly ? undefined : courseConceptUnits.length > 0}
                learningUnits={selectedLearningUnits}
                learningUnitsError={learningUnitsQuery.isError}
                learningUnitsLoading={learningUnitsQuery.isLoading}
                node={selectedNode}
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
                onCenterNode={() => canvasApiRef.current?.centerOn(selectedNode.id)}
                onCollapse={() => setDetailsVisible(false)}
                onOpenEntry={() => openDictionary(selectedNode.id)}
                onOpenOccurrence={readOnly ? undefined : (occurrence) => previewMutation.mutate(occurrence)}
                onSelectEvidence={setSelectedEvidenceKey}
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
                primaryDocumentLabel={selectedPrimaryDocumentLabel}
                relationships={selectedRelationships}
                selectedEvidenceKey={selectedEvidenceKey}
              />
            ) : null}
          </section>
        ) : (
          <section className="knowledge-dictionary-workspace" aria-label="课程本体词典工作区">
            <aside className="knowledge-dictionary-index" aria-label="概念索引">
              <header>
                <span>Term index</span>
                <h2>课程概念</h2>
                <label className="knowledge-graph-search">
                  <Search aria-hidden="true" size={14} />
                  <input
                    aria-label="搜索词典概念"
                    onChange={(event) => setSearchQuery(event.target.value)}
                    placeholder="搜索概念"
                    type="search"
                    value={searchQuery}
                  />
                  {searchQuery ? (
                    <button aria-label="清除词典搜索" onClick={() => setSearchQuery('')} type="button">
                      <X aria-hidden="true" size={13} />
                    </button>
                  ) : null}
                </label>
                <p>
                  {dictionaryMatches.length} / {conceptNodes.length} 个概念
                </p>
              </header>
              <ol>
                {dictionaryMatches.map((node) => (
                  <li key={node.id}>
                    <button
                      aria-pressed={selectedNode?.id === node.id}
                      onClick={() => setSelectedNodeId(node.id)}
                      type="button"
                    >
                      <span>{node.label}</span>
                      <small>{node.frequency ?? 0} 次 · {node.document_count ?? 0} 份资料</small>
                    </button>
                  </li>
                ))}
              </ol>
              {dictionaryMatches.length === 0 ? (
                <p className="knowledge-dictionary-index__empty">
                  <FileSearch aria-hidden="true" size={18} />
                  没有匹配的概念
                </p>
              ) : null}
            </aside>
            <main className="knowledge-dictionary-main">
              {!readOnly ? (
                <KnowledgeDictionaryBuildPanel
                  entry={dictionaryEntryQuery.data ?? undefined}
                  job={dictionaryJobQuery.data ?? undefined}
                  jobError={dictionaryJobQuery.error}
                  mutationError={dictionaryBuildMutation.error}
                  onBuild={() => dictionaryBuildMutation.mutate()}
                  onViewVersion={(version) => {
                    if (selectedConceptKey) {
                      setDictionaryVersionView({ conceptKey: selectedConceptKey, version })
                    }
                  }}
                  pending={dictionaryBuildMutation.isPending}
                  versions={dictionaryVersionsQuery.data?.versions}
                  viewVersion={selectedDictionaryVersion}
                />
              ) : null}
              {entryModel ? (
                <KnowledgeDictionaryEntry
                  conceptLabels={conceptLabels}
                  enrichment={dictionaryEntryQuery.data ?? undefined}
                  entry={entryModel}
                  onAskConcept={
                    readOnly
                      ? undefined
                      : () => {
                          const context = conceptContext(entryModel.concept)
                          navigate('/qa', {
                            state: {
                              suggestedQuestion: conceptQuestion(entryModel.concept.label),
                              startNewConversation: true,
                              ...(context ? { conceptContext: context } : {}),
                            },
                          })
                        }
                  }
                  onOpenDictionaryEvidence={readOnly ? undefined : openDictionaryEvidence}
                  onOpenOccurrence={readOnly ? undefined : (occurrence) => previewMutation.mutate(occurrence)}
                  onSelectEvidence={setSelectedEvidenceKey}
                  onSelectRelationship={(relationship) => setSelectedNodeId(relationship.neighbor.id)}
                  onStartLearning={
                    readOnly
                      ? undefined
                      : () => {
                          navigate('/learning', {
                            state: {
                              knowledgePointTexts: [entryModel.concept.label],
                              noteId: `knowledge-graph:${graph.course_id}:${entryModel.concept.id}`,
                              noteTitle: `概念：${entryModel.concept.label}`,
                              sourceKeys: (entryModel.concept.occurrences ?? []).map(graphSourceKey),
                            },
                          })
                        }
                  }
                  previewLoadingChunkId={
                    previewMutation.isPending ? previewMutation.variables?.chunk_id : undefined
                  }
                  readOnly={readOnly}
                  selectedEvidenceKey={selectedEvidenceKey}
                />
              ) : (
                <div className="knowledge-dictionary-main__empty">
                  <FileSearch aria-hidden="true" size={24} />
                  <h2>选择一个概念</h2>
                  <p>从左侧索引选择一个概念，查看真实课件摘录、学习映射和证据。</p>
                </div>
              )}
            </main>
            {detailsVisible && selectedNode ? (
              <div className="knowledge-dictionary-evidence">
                <KnowledgeDictionaryPanel
                  hasConceptUnits={readOnly ? undefined : courseConceptUnits.length > 0}
                  learningUnits={selectedLearningUnits}
                  learningUnitsError={learningUnitsQuery.isError}
                  learningUnitsLoading={learningUnitsQuery.isLoading}
                  node={selectedNode}
                  onAskConcept={undefined}
                  onCenterNode={openGraph}
                  onCollapse={() => setDetailsVisible(false)}
                  onOpenOccurrence={readOnly ? undefined : (occurrence) => previewMutation.mutate(occurrence)}
                  onSelectEvidence={setSelectedEvidenceKey}
                  onSelectRelationship={(relationship) => setSelectedNodeId(relationship.neighbor.id)}
                  onStartLearning={undefined}
                  previewError={previewMutation.error}
                  previewErrorChunkId={previewMutation.isError ? previewMutation.variables?.chunk_id : undefined}
                  previewLoadingChunkId={previewMutation.isPending ? previewMutation.variables?.chunk_id : undefined}
                  primaryDocumentLabel={selectedPrimaryDocumentLabel}
                  relationships={selectedRelationships}
                  selectedEvidenceKey={selectedEvidenceKey}
                />
              </div>
            ) : (
              <button
                aria-label="显示节点详情"
                className="knowledge-graph-panel-toggle knowledge-graph-details-toggle"
                onClick={() => setDetailsVisible(true)}
                type="button"
              >
                <PanelRightOpen aria-hidden="true" size={15} />
              </button>
            )}
          </section>
        )}
      </div>
      {readOnly ? null : <SourceViewer onClose={() => setPreview(null)} source={preview} />}
    </>
  )
}

function buildFlowGraph(
  graph: KnowledgeGraphResponse,
  layout: GraphLayout,
): {
  nodes: GraphFlowNode[]
  edges: GraphFlowEdge[]
} {
  const placedById = new Map(layout.nodes.map((node) => [node.id, node]))
  const nodes = graph.nodes.flatMap((node) => {
    const placed = placedById.get(node.id)
    return placed ? [toFlowNode(node, placed)] : []
  })
  return { nodes, edges: graph.edges.map(toFlowEdge) }
}

function nodeFocusState(node: GraphFlowNode, relatedNodeIds: ReadonlySet<string>, selectedNodeId?: string): string {
  if (node.data.kind === 'cluster') {
    const conceptNodeIds = (node.data.clusterConceptIds as string[] | undefined) ?? []
    return conceptNodeIds.some((conceptNodeId) => relatedNodeIds.has(conceptNodeId)) ? 'is-related' : 'is-dimmed'
  }
  if (node.id === selectedNodeId) return 'is-selected'
  return relatedNodeIds.has(node.id) ? 'is-related' : 'is-dimmed'
}

function toClusterHeaderNode(cluster: LayoutCluster): GraphFlowNode {
  return {
    id: `cluster:${cluster.documentNodeId ?? 'unassigned'}`,
    ariaLabel: `资料分组：${cluster.label}`,
    className: 'knowledge-graph-cluster-head',
    connectable: false,
    draggable: false,
    position: { x: cluster.headerX, y: cluster.headerY },
    selectable: false,
    initialHeight: CARD_HEIGHT,
    initialWidth: cluster.width - CLUSTER_PADDING * 2,
    style: { height: CARD_HEIGHT, width: cluster.width - CLUSTER_PADDING * 2 },
    data: {
      kind: 'cluster',
      clusterConceptIds: cluster.conceptNodeIds,
      label: <span className="knowledge-graph-cluster-head__label">{cluster.label}</span>,
    },
  }
}

function toFlowNode(node: KnowledgeGraphNode, placed: LayoutNode): GraphFlowNode {
  const meta =
    node.kind === 'concept' ? `${node.frequency ?? 0}` : node.kind === 'document' ? `${node.page_count ?? 0} 页` : null
  return {
    id: node.id,
    position: { x: placed.x, y: placed.y },
    ariaLabel: `查看${nodeKindLabels[node.kind]}：${node.label}`,
    className: `knowledge-node knowledge-node--${node.kind} knowledge-node--${placed.sizeTier}`,
    initialHeight: node.kind === 'course' ? COURSE_HEIGHT : CARD_HEIGHT,
    initialWidth: node.kind === 'course' ? COURSE_WIDTH : CARD_WIDTH,
    style: {
      height: node.kind === 'course' ? COURSE_HEIGHT : CARD_HEIGHT,
      width: node.kind === 'course' ? COURSE_WIDTH : CARD_WIDTH,
    },
    data: {
      kind: node.kind,
      label: (
        <span className="knowledge-node__content">
          <strong>{node.label}</strong>
          {meta ? <small>{meta}</small> : null}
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
    ...(edge.kind === 'co_occurs' ? {} : { markerEnd: { type: MarkerType.ArrowClosed, color } }),
    data: { kind: edge.kind },
    style: {
      stroke: color,
      strokeDasharray: edge.kind === 'co_occurs' ? '5 4' : undefined,
      strokeWidth: Math.min(3, 1 + Math.log2(edge.weight + 1) * 0.45),
      opacity: edge.kind === 'co_occurs' && edge.weight <= 1 ? 0.45 : 1,
    },
  }
}
