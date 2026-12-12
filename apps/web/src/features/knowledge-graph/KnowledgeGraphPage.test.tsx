import { screen, waitFor, within } from '@testing-library/react'
import type { ReactNode } from 'react'
import { useLocation } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { studyApi } from '../../api/client'
import type {
  KnowledgeDictionaryEntry,
  KnowledgeDictionaryJob,
  LearningUnit,
} from '../../api/types'
import { sourcePreview } from '../../test/fixtures'
import { renderInWorkspace } from '../../test/render'
import { describeGraphRelationship, KnowledgeGraphViewer, KnowledgeGraphPage } from './KnowledgeGraphPage'
import {
  KnowledgeDictionaryNotGenerated,
  knowledgeDictionaryApi,
} from './knowledgeDictionaryApi'
import { knowledgeGraphApi, type KnowledgeGraphNode, type KnowledgeGraphResponse } from './knowledgeGraphApi'
import { buildGraphLayout } from './graphLayout'

const flowMocks = vi.hoisted(() => ({
  fitView: vi.fn(),
  flowInteractions: {} as {
    panOnScroll?: boolean
    panOnScrollMode?: string
    panOnScrollSpeed?: number
    zoomOnPinch?: boolean
    zoomOnScroll?: boolean
  },
  renderedNodes: [] as Array<{
    id: string
    ariaLabel?: string
    className?: string
    position?: { x: number; y: number }
  }>,
  renderedEdges: [] as Array<{
    id: string
    className?: string
    label?: unknown
    markerEnd?: unknown
    style?: { strokeDasharray?: string }
  }>,
}))

vi.mock('@xyflow/react', async () => {
  const React = await import('react')
  return {
    Background: () => null,
    Controls: () => null,
    MarkerType: { ArrowClosed: 'arrow-closed' },
    PanOnScrollMode: { Free: 'free', Vertical: 'vertical' },
    ReactFlowProvider: ({ children }: { children: ReactNode }) => children,
    ReactFlow: ({
      children,
      edges,
      nodes,
      onNodeClick,
      onNodeDoubleClick,
      panOnScroll,
      panOnScrollMode,
      panOnScrollSpeed,
      zoomOnPinch,
      zoomOnScroll,
    }: {
      children: ReactNode
      edges: typeof flowMocks.renderedEdges
      nodes: Array<{
        ariaLabel?: string
        className?: string
        data: { label: ReactNode }
        id: string
      }>
      onNodeClick?: (event: unknown, node: (typeof nodes)[number]) => void
      onNodeDoubleClick?: (event: unknown, node: (typeof nodes)[number]) => void
      panOnScroll?: boolean
      panOnScrollMode?: string
      panOnScrollSpeed?: number
      zoomOnPinch?: boolean
      zoomOnScroll?: boolean
    }) => {
      flowMocks.renderedNodes = nodes
      flowMocks.renderedEdges = edges
      flowMocks.flowInteractions = {
        panOnScroll,
        panOnScrollMode,
        panOnScrollSpeed,
        zoomOnPinch,
        zoomOnScroll,
      }
      return (
        <div aria-label="课程概念地图画布">
          {nodes.map((node) => (
            <button
              aria-label={node.ariaLabel}
              className={node.className}
              key={node.id}
              onClick={() => onNodeClick?.({}, node)}
              onDoubleClick={() => onNodeDoubleClick?.({}, node)}
              type="button"
            >
              {node.data.label}
            </button>
          ))}
          {children}
        </div>
      )
    },
    useNodesState: (initialNodes: unknown[]) => {
      const [nodes, setNodes] = React.useState(initialNodes)
      return [nodes, setNodes, vi.fn()]
    },
    useReactFlow: () => ({
      fitView: flowMocks.fitView,
      getViewport: vi.fn(() => ({ x: 0, y: 0, zoom: 1 })),
      setViewport: vi.fn(),
    }),
  }
})

function graphFixture(overrides: Partial<KnowledgeGraphResponse> = {}): KnowledgeGraphResponse {
  return {
    course_id: 'course-1',
    tokenizer_version: 'jieba-test:abc123',
    active_document_count: 1,
    included_document_count: 1,
    source_chunk_count: 2,
    node_limit: 64,
    edge_limit: 160,
    truncated: false,
    nodes: [
      {
        id: 'course:course-1',
        kind: 'course',
        label: '操作系统',
        document_id: null,
        revision_id: null,
        page_count: null,
        frequency: null,
        document_count: null,
        occurrence_count: null,
        occurrences: [],
        occurrences_truncated: false,
      },
      {
        id: 'document:document-1',
        kind: 'document',
        label: '01-process.pdf',
        document_id: 'document-1',
        revision_id: 'revision-1',
        page_count: 8,
        frequency: null,
        document_count: null,
        occurrence_count: null,
        occurrences: [],
        occurrences_truncated: false,
      },
      {
        id: 'concept:process',
        kind: 'concept',
        label: '进程',
        document_id: null,
        revision_id: null,
        page_count: null,
        frequency: 4,
        document_count: 1,
        occurrence_count: 2,
        occurrences: [
          {
            document_id: 'document-1',
            document_name: '01-process.pdf',
            revision_id: 'revision-1',
            chunk_id: 'revision-1:chunk:1',
            locator_kind: 'page',
            page_ordinal: 1,
            section_path: ['进程管理'],
            chunk_ordinal: 1,
            count: 2,
            excerpt: '进程是资源分配和调度的基本单位。',
          },
        ],
        occurrences_truncated: false,
      },
    ],
    edges: [
      {
        id: 'edge:course-document',
        source: 'course:course-1',
        target: 'document:document-1',
        kind: 'contains',
        weight: 1,
      },
      {
        id: 'edge:document-concept',
        source: 'document:document-1',
        target: 'concept:process',
        kind: 'mentions',
        weight: 4,
      },
    ],
    ...overrides,
  }
}

function conceptNode(id: string, label: string): KnowledgeGraphNode {
  return {
    id,
    kind: 'concept',
    label,
    document_id: null,
    revision_id: null,
    page_count: null,
    frequency: 2,
    document_count: 1,
    occurrence_count: 1,
    occurrences: [],
    occurrences_truncated: false,
  }
}

function actionableGraphFixture(): KnowledgeGraphResponse {
  const graph = graphFixture()
  return {
    ...graph,
    nodes: [
      ...graph.nodes,
      { ...conceptNode('concept:scheduling', '调度'), search_aliases: ['排程'] },
      conceptNode('concept:thread', '线程'),
      conceptNode('concept:memory', '内存'),
    ],
    edges: [
      ...graph.edges,
      {
        id: 'edge:process-scheduling',
        source: 'concept:process',
        target: 'concept:scheduling',
        kind: 'co_occurs',
        weight: 4,
      },
      {
        id: 'edge:process-thread',
        source: 'concept:process',
        target: 'concept:thread',
        kind: 'co_occurs',
        weight: 3,
      },
      {
        id: 'edge:scheduling-thread',
        source: 'concept:scheduling',
        target: 'concept:thread',
        kind: 'co_occurs',
        weight: 2,
      },
    ],
  }
}

function learningUnitFixture(overrides: Partial<LearningUnit> = {}): LearningUnit {
  return {
    id: 'unit-process',
    course_id: 'course-1',
    canonical_key: 'concept:进程',
    label: '进程',
    kind: 'concept',
    parent_id: null,
    status: 'available',
    practice_mode: 'knowledge_recall',
    practice_status: 'ready',
    evidence_chunk_count: 1,
    evidence_char_count: 24,
    mastery_level: 'learning',
    next_review_at: null,
    sources: [
      {
        chunk_id: 'revision-1:chunk:1',
        content_sha256: 'a'.repeat(64),
        document_id: 'document-1',
        locator: { kind: 'page', ordinal: 1 },
        revision_id: 'revision-1',
        status: 'valid',
      },
    ],
    ...overrides,
  }
}

function LocationProbe() {
  const location = useLocation()
  return (
    <output data-testid="location">{JSON.stringify({ pathname: location.pathname, state: location.state })}</output>
  )
}

describe('KnowledgeGraphPage', () => {
  beforeEach(() => {
    flowMocks.fitView.mockClear()
    flowMocks.flowInteractions = {}
    flowMocks.renderedNodes = []
    flowMocks.renderedEdges = []
    vi.spyOn(studyApi, 'listLearningUnits').mockResolvedValue([])
    vi.spyOn(knowledgeDictionaryApi, 'getEntry').mockRejectedValue(
      new KnowledgeDictionaryNotGenerated(),
    )
    vi.spyOn(knowledgeDictionaryApi, 'getLatestJob').mockResolvedValue(null)
    vi.spyOn(knowledgeDictionaryApi, 'listVersions').mockImplementation((_courseId, conceptKey) =>
      Promise.resolve({ concept_key: conceptKey, versions: [] }),
    )
  })

  it('describes deterministic relationship semantics and handles undirected ordering', () => {
    const graph = actionableGraphFixture()
    const nodesById = new Map(graph.nodes.map((node) => [node.id, node]))

    expect(describeGraphRelationship(graph.edges[0]!, nodesById)).toBe('操作系统包含资料“01-process.pdf”。')
    expect(describeGraphRelationship(graph.edges[1]!, nodesById)).toBe('资料“01-process.pdf”包含概念“进程”4 次。')
    expect(describeGraphRelationship(graph.edges[2]!, nodesById)).toBe('概念“进程”和“调度”共同出现在 4 个内容片段中。')
    expect(describeGraphRelationship(graph.edges[2]!, nodesById, 'concept:scheduling')).toBe(
      '概念“调度”和“进程”共同出现在 4 个内容片段中。',
    )
    expect(describeGraphRelationship({ ...graph.edges[2]!, source: 'concept:missing' }, nodesById)).toBeNull()
  })

  it('renders a stable loading state while the graph request is pending', () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockImplementation(
      () => new Promise<KnowledgeGraphResponse>(() => undefined),
    )

    renderInWorkspace(<KnowledgeGraphPage />)

    expect(screen.getByText('加载概念地图')).toBeInTheDocument()
  })

  it('selects nodes and exposes traceable concept occurrences', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(graphFixture())
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    expect(await screen.findByText('1 份资料 · 1 个高频概念')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '进程' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '查看概念：进程' }))

    expect(screen.getByRole('heading', { name: '进程' })).toBeInTheDocument()
    expect(screen.getByText('第 1 页 · 第 1 个内容片段 · 出现 2 次')).toBeInTheDocument()
    expect(screen.getByText('进程是资源分配和调度的基本单位。')).toBeInTheDocument()
    expect(screen.queryByText('revision-1:chunk:1')).not.toBeInTheDocument()
  })

  it('fits the rendered graph from the icon control', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(graphFixture())
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    await screen.findByLabelText('课程概念地图画布')
    await user.click(screen.getByRole('button', { name: '适配概念地图视图' }))

    await waitFor(() => expect(flowMocks.fitView).toHaveBeenCalledWith({ duration: 240, padding: 0.18 }))
  })

  it('uses free wheel panning while keeping pinch zoom available', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(graphFixture())

    renderInWorkspace(<KnowledgeGraphPage />)

    await screen.findByLabelText('课程概念地图画布')
    expect(flowMocks.flowInteractions).toEqual({
      panOnScroll: true,
      panOnScrollMode: 'free',
      panOnScrollSpeed: 0.9,
      zoomOnPinch: true,
      zoomOnScroll: false,
    })
  })

  it('keeps the map undimmed until a node is selected', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(actionableGraphFixture())
    renderInWorkspace(<KnowledgeGraphPage />)

    await screen.findByLabelText('课程概念地图画布')

    for (const node of flowMocks.renderedNodes) {
      expect(node.className ?? '').not.toContain('is-dimmed')
      expect(node.className ?? '').not.toContain('is-selected')
    }
    for (const edge of flowMocks.renderedEdges) {
      expect(edge.className ?? '').toBe('')
    }
  })

  it('dims unrelated nodes and edges instead of hiding them', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(actionableGraphFixture())
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    await screen.findByLabelText('课程概念地图画布')
    // Documents are folded by default, so this test opts back into the full graph.
    await user.click(screen.getByRole('button', { name: '全部节点' }))
    await user.click(screen.getByRole('button', { name: '查看概念：进程' }))

    const relationships = screen.getByRole('list', { name: '当前节点关系' })
    expect(within(relationships).getByText('资料“01-process.pdf”包含概念“进程”4 次。')).toBeInTheDocument()
    expect(within(relationships).getByText('概念“进程”和“调度”共同出现在 4 个内容片段中。')).toBeInTheDocument()
    expect(within(relationships).queryByText('概念“调度”和“线程”共同出现在 2 个内容片段中。')).not.toBeInTheDocument()

    await user.click(
      within(relationships).getByRole('button', {
        name: '查看关系证据：概念“进程”和“调度”共同出现在 4 个内容片段中。',
      }),
    )
    expect(screen.getByRole('heading', { name: '调度' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '查看概念：进程' }))

    // Every node stays on the canvas; only the emphasis changes.
    const nodeClass = (name: string) => screen.getByRole('button', { name }).className
    expect(nodeClass('查看概念：进程')).toContain('is-selected')
    expect(nodeClass('查看资料：01-process.pdf')).toContain('is-related')
    expect(nodeClass('查看概念：调度')).toContain('is-related')
    expect(nodeClass('查看概念：线程')).toContain('is-related')
    expect(nodeClass('查看概念：内存')).toContain('is-dimmed')
    expect(nodeClass('查看课程：操作系统')).toContain('is-dimmed')

    const edgeClass = (id: string) => flowMocks.renderedEdges.find((edge) => edge.id === id)?.className ?? ''
    expect(flowMocks.renderedEdges).toHaveLength(actionableGraphFixture().edges.length)
    expect(edgeClass('edge:document-concept')).toContain('is-focused')
    expect(edgeClass('edge:process-scheduling')).toContain('is-focused')
    expect(edgeClass('edge:process-thread')).toContain('is-focused')
    expect(edgeClass('edge:scheduling-thread')).toContain('is-dimmed')
    expect(edgeClass('edge:course-document')).toContain('is-dimmed')

    await user.click(screen.getByRole('button', { name: '全览' }))

    expect(nodeClass('查看概念：内存')).not.toContain('is-dimmed')
    expect(nodeClass('查看概念：进程')).not.toContain('is-selected')
    expect(edgeClass('edge:scheduling-thread')).toBe('')
  })

  it('centers the canvas on the selected node from the details panel', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(graphFixture())
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    await user.click(await screen.findByRole('button', { name: '查看概念：进程' }))

    flowMocks.fitView.mockClear()
    await user.click(screen.getByRole('button', { name: '居中' }))

    expect(flowMocks.fitView).toHaveBeenCalledWith({
      duration: 240,
      nodes: [{ id: 'concept:process' }],
      padding: 0.6,
      maxZoom: 1.15,
    })
  })

  it('collapses both floating panels to free canvas space', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(graphFixture())
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    await screen.findByLabelText('课程概念地图画布')
    expect(screen.getByLabelText('概念地图控制')).toBeInTheDocument()
    expect(screen.getByLabelText('节点详情')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '隐藏控制面板' }))
    expect(screen.queryByLabelText('概念地图控制')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '显示控制面板' }))
    expect(screen.getByLabelText('概念地图控制')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '收起节点详情' }))
    expect(screen.queryByLabelText('节点详情')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '显示节点详情' }))
    expect(screen.getByLabelText('节点详情')).toBeInTheDocument()
  })

  it('searches nodes with direct-neighbor context and keeps node filters in sync', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(actionableGraphFixture())
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    await screen.findByLabelText('课程概念地图画布')
    await user.click(screen.getByRole('button', { name: '资料' }))
    expect(screen.getByRole('button', { name: '查看资料：01-process.pdf' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '查看概念：进程' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '查看课程：操作系统' })).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '全部节点' }))
    const search = screen.getByRole('searchbox', { name: '搜索概念或资料' })
    await user.type(search, '排程')

    expect(screen.getByRole('button', { name: '定位概念：调度' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '查看概念：进程' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '查看概念：线程' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '查看课程：操作系统' })).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '资料' }))

    expect(screen.getByText('没有匹配的节点')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '定位概念：调度' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '查看概念：调度' })).not.toBeInTheDocument()
  })

  it('matches a concept to learning status and launches its practice scope', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(graphFixture())
    vi.mocked(studyApi.listLearningUnits).mockResolvedValue([learningUnitFixture()])
    const { user } = renderInWorkspace(
      <>
        <KnowledgeGraphPage />
        <LocationProbe />
      </>,
    )

    await user.click(await screen.findByRole('button', { name: '查看概念：进程' }))

    expect(await screen.findByText('学习中 · 可练习')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '开始练习：进程' }))

    expect(screen.getByTestId('location')).toHaveTextContent('"pathname":"/learning"')
    expect(screen.getByTestId('location')).toHaveTextContent('"knowledgePointTexts":["进程"]')
    expect(screen.getByTestId('location')).toHaveTextContent('"noteTitle":"概念：进程"')
  })

  it('hints at the practice page when the course has no concept learning units', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(graphFixture())
    vi.mocked(studyApi.listLearningUnits).mockResolvedValue([
      learningUnitFixture({ id: 'unit-section', kind: 'section', label: '第一章', sources: [] }),
    ])
    renderInWorkspace(<KnowledgeGraphPage />)

    expect(
      await screen.findByText('当前课程还没有概念级学习单元，在「练习」页重新生成后这里会显示掌握度。'),
    ).toBeInTheDocument()
    expect(screen.queryByText('尚未匹配到同名学习单元。')).not.toBeInTheDocument()
  })

  it('keeps the no-match message when concept units exist but none line up', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(graphFixture())
    vi.mocked(studyApi.listLearningUnits).mockResolvedValue([
      learningUnitFixture({ id: 'unit-other', kind: 'concept', label: '无关目标', sources: [] }),
    ])
    renderInWorkspace(<KnowledgeGraphPage />)

    expect(await screen.findByText('尚未匹配到同名学习单元。')).toBeInTheDocument()
    expect(
      screen.queryByText('当前课程还没有概念级学习单元，在「练习」页重新生成后这里会显示掌握度。'),
    ).not.toBeInTheDocument()
  })

  it('renders co-occurrence as dashed, undirected, and without a weight label', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(actionableGraphFixture())

    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    await screen.findByLabelText('课程概念地图画布')
    await user.click(screen.getByRole('button', { name: '全部节点' }))
    const contains = flowMocks.renderedEdges.find((edge) => edge.id === 'edge:course-document')
    const coOccurrence = flowMocks.renderedEdges.find((edge) => edge.id === 'edge:process-scheduling')
    expect(contains).toHaveProperty('markerEnd')
    expect(coOccurrence).not.toHaveProperty('markerEnd')
    expect(coOccurrence?.style?.strokeDasharray).toBe('5 4')
    expect(coOccurrence?.label).toBeUndefined()
  })

  it('opens in the concept-first view and reveals documents and the course on demand', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(graphFixture())
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    await screen.findByLabelText('课程概念地图画布')
    expect(screen.getByRole('button', { name: '查看概念：进程' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '查看资料：01-process.pdf' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '查看课程：操作系统' })).not.toBeInTheDocument()
    expect(screen.getByText('资料层已折叠，切换到「资料」或「全部」可展开。')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '全部节点' }))

    expect(screen.getByRole('button', { name: '查看资料：01-process.pdf' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '查看课程：操作系统' })).toBeInTheDocument()
    expect(screen.getByText('当前课程中已就绪的资料与高频概念。')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '资料分组：01-process.pdf' })).not.toBeInTheDocument()
  })

  it('labels the document cluster without letting the label steal the selection', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(graphFixture())
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    await screen.findByLabelText('课程概念地图画布')
    const header = screen.getByRole('button', { name: '资料分组：01-process.pdf' })
    await user.click(header)

    expect(screen.getByRole('heading', { name: '进程' })).toBeInTheDocument()
  })

  it('hands the four strongest unique concept anchors to a fresh QA draft', async () => {
    const graph = graphFixture()
    const concept = graph.nodes.find((node) => node.kind === 'concept')
    const baseOccurrence = concept?.occurrences?.[0]
    expect(baseOccurrence).toBeDefined()
    if (!concept || !baseOccurrence) return
    concept.occurrences = [
      {
        ...baseOccurrence,
        chunk_id: 'chunk-shared',
        count: 10,
        page_ordinal: 5,
        chunk_ordinal: 9,
      },
      {
        ...baseOccurrence,
        chunk_id: 'chunk-shared',
        count: 9,
        page_ordinal: 1,
        chunk_ordinal: 1,
      },
      {
        ...baseOccurrence,
        chunk_id: 'chunk-page-3',
        count: 8,
        page_ordinal: 3,
        chunk_ordinal: 2,
      },
      {
        ...baseOccurrence,
        chunk_id: 'chunk-page-1-late',
        count: 8,
        page_ordinal: 1,
        chunk_ordinal: 4,
      },
      {
        ...baseOccurrence,
        chunk_id: 'chunk-page-1-early',
        count: 8,
        page_ordinal: 1,
        chunk_ordinal: 1,
      },
      {
        ...baseOccurrence,
        chunk_id: 'chunk-over-limit',
        count: 7,
        page_ordinal: 1,
        chunk_ordinal: 1,
      },
    ]
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(graph)
    const { user } = renderInWorkspace(
      <>
        <KnowledgeGraphPage />
        <LocationProbe />
      </>,
    )

    await user.click(await screen.findByRole('button', { name: '查看概念：进程' }))
    await user.click(screen.getByRole('button', { name: '围绕此概念提问' }))

    expect(screen.getByTestId('location')).toHaveTextContent(
      JSON.stringify({
        pathname: '/qa',
        state: {
          suggestedQuestion: '根据当前课程资料，概括“进程”在课程内容中的含义，并说明它与直接关联概念的联系。',
          startNewConversation: true,
          conceptContext: {
            label: '进程',
            anchors: [
              {
                document_id: 'document-1',
                revision_id: 'revision-1',
                chunk_id: 'chunk-shared',
              },
              {
                document_id: 'document-1',
                revision_id: 'revision-1',
                chunk_id: 'chunk-page-1-early',
              },
              {
                document_id: 'document-1',
                revision_id: 'revision-1',
                chunk_id: 'chunk-page-1-late',
              },
              {
                document_id: 'document-1',
                revision_id: 'revision-1',
                chunk_id: 'chunk-page-3',
              },
            ],
          },
        },
      }),
    )
  })

  it('keeps the shared admin viewer read-only', async () => {
    const previewSource = vi.spyOn(studyApi, 'getKnowledgeGraphSourcePreview')
    const { user } = renderInWorkspace(<KnowledgeGraphViewer graph={graphFixture()} readOnly />)

    await user.click(screen.getByRole('button', { name: '查看概念：进程' }))

    expect(screen.getByRole('heading', { name: '进程' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '围绕此概念提问' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '查看原文' })).not.toBeInTheDocument()
    expect(previewSource).not.toHaveBeenCalled()
  })

  it('opens a Markdown occurrence with section-aware source positioning', async () => {
    const graph = graphFixture()
    const concept = graph.nodes.find((node) => node.kind === 'concept')
    const occurrence = concept?.occurrences?.[0]
    expect(occurrence).toBeDefined()
    if (!occurrence) return
    occurrence.locator_kind = 'section'
    occurrence.page_ordinal = 2
    occurrence.section_path = ['进程管理', '调度']
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(graph)
    vi.spyOn(studyApi, 'getKnowledgeGraphSourcePreview').mockResolvedValue(
      sourcePreview({
        source_id: occurrence.chunk_id,
        document_name: occurrence.document_name,
        locator: { kind: 'section', ordinal: 2 },
        section_path: occurrence.section_path,
        media_type: 'text/markdown',
        read_url: '/api/v1/courses/course-1/knowledge-graph/source/content',
      }),
    )
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response('# 基础\n\n前一章。\n\n## 调度\n\n就绪队列。', {
          status: 200,
          headers: { 'Content-Type': 'text/markdown' },
        }),
      ),
    )
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    await user.click(await screen.findByRole('button', { name: '查看概念：进程' }))
    expect(screen.getByText(/进程管理 \/ 调度/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '查看原文' }))

    expect(studyApi.getKnowledgeGraphSourcePreview).toHaveBeenCalledWith(
      'course-1',
      occurrence.revision_id,
      occurrence.chunk_id,
    )
    expect(await screen.findByRole('heading', { name: '调度' })).toBeInTheDocument()
    expect(screen.queryByText('前一章。')).not.toBeInTheDocument()
  })

  it('shows a preview failure beside the graph occurrence that was opened', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(graphFixture())
    vi.spyOn(studyApi, 'getKnowledgeGraphSourcePreview').mockRejectedValue(new Error('请先转换为 PDF 后重新上传。'))
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    await user.click(await screen.findByRole('button', { name: '查看概念：进程' }))
    await user.click(screen.getByRole('button', { name: '查看原文' }))

    const alert = await screen.findByRole('alert')
    const occurrenceItem = alert.closest('li')
    expect(occurrenceItem).not.toBeNull()
    expect(within(occurrenceItem!).getByText('01-process.pdf')).toBeVisible()
    expect(alert).toHaveTextContent('请先转换为 PDF 后重新上传。')
  })

  it('renders a source-aware empty state when no concepts qualify', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(
      graphFixture({
        active_document_count: 0,
        included_document_count: 0,
        source_chunk_count: 0,
        nodes: graphFixture().nodes.slice(0, 1),
        edges: [],
      }),
    )

    renderInWorkspace(<KnowledgeGraphPage />)

    expect(await screen.findByText('暂无高频概念')).toBeInTheDocument()
    expect(screen.getByText('当前课程没有已就绪资料。')).toBeInTheDocument()
  })

  it('shows an error and retries both graph requests', async () => {
    const getGraph = vi
      .spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph')
      .mockRejectedValue(new Error('本地知识图谱 API 不可用'))
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    expect(await screen.findByText('本地知识图谱 API 不可用')).toBeInTheDocument()
    getGraph.mockResolvedValue(graphFixture())
    await user.click(screen.getByRole('button', { name: '重试' }))

    expect(await screen.findByLabelText('课程概念地图画布')).toBeInTheDocument()
    expect(getGraph.mock.calls.length).toBeGreaterThanOrEqual(2)
  })

  it('starts with the expanded graph and can fold back to core concepts', async () => {
    const coreGraph = graphFixture({ truncated: true })
    const expandedGraph = { ...actionableGraphFixture(), truncated: false }
    const getGraph = vi
      .spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph')
      .mockImplementation((_courseId, options) => Promise.resolve(options?.expanded ? expandedGraph : coreGraph))
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    await screen.findByLabelText('课程概念地图画布')
    expect(await screen.findByRole('button', { name: '查看概念：内存' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '只看核心概念' })).toBeInTheDocument()
    expect(screen.queryByText('已达接口上限')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '只看核心概念' }))

    expect(await screen.findByText('已聚焦核心概念')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '查看概念：内存' })).not.toBeInTheDocument()
    await waitFor(() =>
      expect(getGraph).toHaveBeenCalledWith('course-1', expect.objectContaining({ expanded: false })),
    )

    await user.click(screen.getByRole('button', { name: '显示更多' }))

    expect(await screen.findByRole('button', { name: '查看概念：内存' })).toBeInTheDocument()
    expect(screen.queryByText('已聚焦核心概念')).not.toBeInTheDocument()
  })

  it('moves surviving core nodes onto their expanded layout coordinates', async () => {
    const coreGraph = graphFixture({ truncated: true })
    const expandedGraph = { ...actionableGraphFixture(), truncated: false }
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockImplementation((_courseId, options) =>
      Promise.resolve(options?.expanded ? expandedGraph : coreGraph),
    )
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    await screen.findByLabelText('课程概念地图画布')
    await screen.findByRole('button', { name: '查看概念：内存' })
    await user.click(screen.getByRole('button', { name: '只看核心概念' }))
    await waitFor(() => expect(screen.queryByRole('button', { name: '查看概念：内存' })).not.toBeInTheDocument())
    const corePosition = flowMocks.renderedNodes.find((node) => node.id === 'concept:process')?.position

    await user.click(screen.getByRole('button', { name: '显示更多' }))
    await screen.findByRole('button', { name: '查看概念：内存' })

    const expandedLayout = buildGraphLayout(expandedGraph).nodes.find((node) => node.id === 'concept:process')!
    const expandedPosition = flowMocks.renderedNodes.find((node) => node.id === 'concept:process')?.position
    expect(expandedPosition).toEqual({ x: expandedLayout.x, y: expandedLayout.y })
    expect(expandedPosition).not.toEqual(corePosition)
  })

  it('keeps the full graph available when the expanded view already fits', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(graphFixture())
    renderInWorkspace(<KnowledgeGraphPage />)

    await screen.findByLabelText('课程概念地图画布')
    expect(screen.queryByText('已聚焦核心概念')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '显示更多' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '只看核心概念' })).toBeInTheDocument()
  })

  it('marks the API ceiling when the expanded request is still truncated', async () => {
    const coreGraph = graphFixture({ truncated: true })
    const expandedGraph = { ...actionableGraphFixture(), truncated: true }
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockImplementation((_courseId, options) =>
      Promise.resolve(options?.expanded ? expandedGraph : coreGraph),
    )
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    await screen.findByLabelText('课程概念地图画布')
    expect(await screen.findByText('已达接口上限')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '只看核心概念' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '只看核心概念' }))

    expect(await screen.findByText('已聚焦核心概念')).toBeInTheDocument()
    expect(screen.queryByText('已达接口上限')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '显示更多' })).toBeInTheDocument()
  })

  it('opens the evidence-backed dictionary entry and returns to the graph with its selection', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(actionableGraphFixture())
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    await user.click(await screen.findByRole('button', { name: '查看概念：进程' }))
    await user.click(screen.getByRole('button', { name: '打开完整词典条目' }))

    const dictionary = screen.getByLabelText('课程本体词典工作区')
    expect(within(dictionary).getByRole('heading', { name: '进程', level: 2 })).toBeInTheDocument()
    expect(within(dictionary).getByRole('heading', { name: '课件摘录' })).toBeInTheDocument()
    expect(within(dictionary).getByRole('heading', { name: '学习映射' })).toBeInTheDocument()
    expect(within(dictionary).getByText(/结构化定义、适用范围和使用约束需要在词典补全阶段生成/)).toBeInTheDocument()
    expect(within(dictionary).getByText('尚未补全。这里不会用通用套话代替课程约束，补全内容必须逐条关联课件证据。')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '全景图谱' }))

    expect(await screen.findByLabelText('课程概念地图画布')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '进程' })).toBeInTheDocument()
  })

  it('opens the dictionary on a concept double click', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(actionableGraphFixture())
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    await user.dblClick(await screen.findByRole('button', { name: '查看概念：线程' }))

    expect(screen.getByLabelText('课程本体词典工作区')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '线程', level: 2 })).toBeInTheDocument()
  })

  it('shows only outgoing relationship labels by default and can show all labels', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(actionableGraphFixture())
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    await screen.findByLabelText('课程概念地图画布')
    expect(flowMocks.renderedEdges.every((edge) => edge.label === undefined)).toBe(true)

    await user.click(screen.getByRole('button', { name: '查看概念：进程' }))

    expect(flowMocks.renderedEdges.find((edge) => edge.id === 'edge:document-concept')?.label).toBeUndefined()
    expect(flowMocks.renderedEdges.find((edge) => edge.id === 'edge:process-scheduling')?.label).toBe('共现')

    await user.click(screen.getByRole('button', { name: '显示全部关系标签' }))

    expect(flowMocks.renderedEdges.every((edge) => edge.label !== undefined)).toBe(true)
    expect(screen.getByRole('button', { name: '隐藏全部关系标签' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('filters the dictionary index with the shared search text', async () => {
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(actionableGraphFixture())
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    await screen.findByLabelText('课程概念地图画布')
    await user.click(screen.getByRole('button', { name: '词典条目' }))

    const index = screen.getByLabelText('概念索引')
    expect(within(index).getByText('4 / 4 个概念')).toBeInTheDocument()
    await user.type(within(index).getByRole('searchbox', { name: '搜索词典概念' }), '排程')

    expect(within(index).getByText('1 / 4 个概念')).toBeInTheDocument()
    expect(within(index).getByRole('button', { name: /调度/ })).toBeInTheDocument()
    expect(within(index).queryByRole('button', { name: /线程/ })).not.toBeInTheDocument()

    await user.clear(within(index).getByRole('searchbox', { name: '搜索词典概念' }))
    await user.type(within(index).getByRole('searchbox', { name: '搜索词典概念' }), '不存在')
    expect(within(index).getByText('没有匹配的概念')).toBeInTheDocument()
  })

  it('keeps dictionary actions read-only for the shared admin viewer', async () => {
    const { user } = renderInWorkspace(<KnowledgeGraphViewer graph={actionableGraphFixture()} readOnly />)

    await screen.findByLabelText('课程概念地图画布')
    await user.click(screen.getByRole('button', { name: '词典条目' }))

    expect(screen.getByLabelText('课程本体词典工作区')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '问这个概念' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '开始练习' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '查看原文' })).not.toBeInTheDocument()
  })

  it('renders only server-validated enrichment claims and version metadata', async () => {
    const evidence = {
      id: 'evidence-1',
      document_id: 'document-1',
      document_name: '01-process.pdf',
      revision_id: 'revision-1',
      chunk_id: 'chunk-1',
      locator_kind: 'page' as const,
      page_ordinal: 1,
      section_path: ['进程管理'],
      chunk_ordinal: 1,
      quote: '进程是资源分配和调度的基本单位。',
    }
    const enrichment: KnowledgeDictionaryEntry = {
      id: 'entry-1',
      course_id: 'course-1',
      concept_key: 'concept:process',
      version: 2,
      status: 'active',
      stale: false,
      source_fingerprint: 'a'.repeat(64),
      prompt_version: 'knowledge-dictionary-v1',
      provider_alias: 'deepseek',
      provider_model: 'cheap-model',
      usage: { input_tokens: 100, output_tokens: 20 },
      failure_code: null,
      failure_summary: null,
      created_at: '2026-11-15T00:00:00Z',
      updated_at: '2026-11-15T00:01:00Z',
      activated_at: '2026-11-15T00:01:00Z',
      claims: [
        {
          id: 'claim-definition',
          kind: 'definition',
          text: '进程是操作系统资源分配和调度的基本单位。',
          constraint_kind: null,
          relation_type: null,
          target_concept_key: null,
          ordinal: 0,
          evidence: [evidence],
        },
        {
          id: 'claim-scope',
          kind: 'scope',
          text: '用于分析进程与线程的区别。',
          constraint_kind: null,
          relation_type: null,
          target_concept_key: null,
          ordinal: 1,
          evidence: [evidence],
        },
        {
          id: 'claim-constraint',
          kind: 'constraint',
          text: '不能把线程当成资源分配的基本单位。',
          constraint_kind: 'misconception',
          relation_type: null,
          target_concept_key: null,
          ordinal: 2,
          evidence: [evidence],
        },
        {
          id: 'claim-relation',
          kind: 'relation',
          text: '进程与调度直接相关。',
          constraint_kind: null,
          relation_type: 'related',
          target_concept_key: 'concept:scheduling',
          ordinal: 3,
          evidence: [evidence],
        },
      ],
    }
    vi.mocked(knowledgeDictionaryApi.getEntry).mockResolvedValue(enrichment)
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(actionableGraphFixture())
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    await user.click(await screen.findByRole('button', { name: '查看概念：进程' }))
    await user.click(screen.getByRole('button', { name: '打开完整词典条目' }))

    const dictionary = screen.getByLabelText('课程本体词典工作区')
    expect(await within(dictionary).findByText('词典 v2')).toBeInTheDocument()
    expect(within(dictionary).getByText('进程是操作系统资源分配和调度的基本单位。')).toBeInTheDocument()
    expect(within(dictionary).getByText('用于分析进程与线程的区别。')).toBeInTheDocument()
    expect(within(dictionary).getByText('不能把线程当成资源分配的基本单位。')).toBeInTheDocument()
    const semanticSection = within(dictionary)
      .getByRole('heading', { name: '词典语义关系' })
      .closest('section')
    expect(semanticSection).not.toBeNull()
    expect(within(semanticSection!).getByText('调度')).toBeInTheDocument()
    expect(within(dictionary).getAllByRole('button', { name: /01-process\.pdf/ }).length).toBeGreaterThan(0)
  })

  it('creates a current-concept build job only when the user clicks', async () => {
    const job: KnowledgeDictionaryJob = {
      id: 'job-1',
      status: 'pending',
      source_fingerprint: 'b'.repeat(64),
      requested_count: 1,
      completed_count: 0,
      failed_count: 0,
      attempt_count: 0,
      failure_code: null,
      runner_enabled: true,
      created_at: '2026-11-15T00:00:00Z',
      updated_at: '2026-11-15T00:00:00Z',
      completed_at: null,
    }
    const createJob = vi.spyOn(knowledgeDictionaryApi, 'createJob').mockResolvedValue(job)
    vi.spyOn(knowledgeGraphApi, 'getCourseKnowledgeGraph').mockResolvedValue(actionableGraphFixture())
    const { user } = renderInWorkspace(<KnowledgeGraphPage />)

    await user.click(await screen.findByRole('button', { name: '查看概念：进程' }))
    await user.click(screen.getByRole('button', { name: '打开完整词典条目' }))
    expect(createJob).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: '补全当前概念' }))

    expect(createJob).toHaveBeenCalledWith('course-1', ['concept:process'])
  })
})
