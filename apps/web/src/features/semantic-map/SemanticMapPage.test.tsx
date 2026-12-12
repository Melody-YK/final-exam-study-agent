import { act, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { studyApi } from '../../api/client'
import type { SemanticMapPoint, SemanticMapResponse } from '../../api/types'
import { sourcePreview } from '../../test/fixtures'
import { renderInWorkspace } from '../../test/render'
import { SemanticMapPage } from './SemanticMapPage'

const deckCallbacks = vi.hoisted(() => ({
  onSelect: null as null | ((point: SemanticMapPoint) => void),
}))

vi.mock('./SemanticMapDeck', () => ({
  SemanticMapDeck: ({
    onSelect,
    overlayChunkIds,
    points,
    searchMatchIds,
  }: {
    onSelect: (point: SemanticMapPoint) => void
    overlayChunkIds?: Set<string>
    points: SemanticMapPoint[]
    searchMatchIds?: Set<string>
  }) => {
    deckCallbacks.onSelect = onSelect
    return (
      <button
        data-overlay={overlayChunkIds ? [...overlayChunkIds].join(',') : ''}
        data-search={searchMatchIds ? [...searchMatchIds].join(',') : ''}
        onClick={() => points[0] && onSelect(points[0])}
        type="button"
      >
        模拟语义点
      </button>
    )
  },
}))

const readyMap: SemanticMapResponse = {
  course_id: 'course-1',
  status: 'ready',
  version_id: 'version-1',
  source_fingerprint: 'a'.repeat(64),
  point_count: 1,
  bounds: { min_x: 0, max_x: 0, min_y: 0, max_y: 0 },
  algorithm: 'deterministic',
  algorithm_version: 'semantic-map-projection-v2',
  parameters: {},
  random_seed: null,
  embedding_model_id: 'model-1',
  embedding_provider: 'provider',
  embedding_model: 'embedding',
  dimensions: 3,
  points: [
    {
      chunk_id: 'chunk-1',
      revision_id: 'revision-1',
      document_id: 'document-1',
      document_name: 'chapter-1.pdf',
      x: 0,
      y: 0,
      locator_kind: 'page',
      page_ordinal: 3,
      chunk_ordinal: 1,
      section_path: ['Memory'],
      excerpt: 'Virtual memory separates logical and physical address spaces.',
      content_sha256: 'b'.repeat(64),
    },
  ],
}

describe('SemanticMapPage', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('renders a published map and opens the authorized source preview', async () => {
    vi.spyOn(studyApi, 'getSemanticMap').mockResolvedValue(readyMap)
    const preview = vi
      .spyOn(studyApi, 'getKnowledgeGraphSourcePreview')
      .mockResolvedValue(sourcePreview({ document_name: 'chapter-1.pdf', quote: 'Virtual memory source text.' }))
    const { user } = renderInWorkspace(<SemanticMapPage />)

    expect(await screen.findByText(/1 个内容块/)).toBeVisible()
    await user.click(await screen.findByRole('button', { name: '模拟语义点' }))
    expect(screen.getByRole('heading', { name: 'chapter-1.pdf' })).toBeVisible()
    await user.click(screen.getByRole('button', { name: '查看原文' }))

    expect(preview).toHaveBeenCalledWith('course-1', 'revision-1', 'chunk-1')
    expect(await screen.findByRole('dialog', { name: '来源' })).toBeVisible()
  })

  it('searches and highlights matches via the authorized search endpoint', async () => {
    vi.spyOn(studyApi, 'getSemanticMap').mockResolvedValue(readyMap)
    const search = vi.spyOn(studyApi, 'searchSemanticMap').mockResolvedValue({
      map_version_id: 'version-1',
      total: 1,
      truncated: false,
      matches: [
        {
          chunk_id: 'chunk-1',
          revision_id: 'revision-1',
          document_id: 'document-1',
          document_name: 'chapter-1.pdf',
          page_ordinal: 3,
          chunk_ordinal: 1,
          section_path: ['Memory'],
          x: 0,
          y: 0,
        },
      ],
    })
    const { user } = renderInWorkspace(<SemanticMapPage />)

    await screen.findByRole('button', { name: '模拟语义点' })
    await user.type(screen.getByLabelText('搜索内容块'), 'virtual memory')
    await user.click(screen.getByRole('button', { name: '搜索' }))

    await waitFor(() =>
      expect(search).toHaveBeenCalledWith('course-1', {
        query: 'virtual memory',
        limit: 200,
      }),
    )
    expect(await screen.findByText(/1 个匹配/)).toBeVisible()
    expect(screen.getByRole('button', { name: '模拟语义点' }).dataset.search).toContain('revision-1\u0000chunk-1')
  })

  it('keeps a loaded retrieval overlay after removing the deep-link query parameter', async () => {
    vi.spyOn(studyApi, 'getSemanticMap').mockResolvedValue(readyMap)
    vi.spyOn(studyApi, 'getSemanticMapQueryOverlay').mockResolvedValue({
      query_id: 'query-1',
      query_status: 'answered',
      map_version_id: 'version-1',
      rounds: [
        {
          index: 0,
          candidate_count: 1,
          eligible_count: 1,
          active_index: true,
          retrieval_trace_id: 'trace-1',
        },
      ],
      candidates: [
        {
          chunk_id: 'chunk-1',
          revision_id: 'revision-1',
          document_id: 'document-1',
          document_name: 'chapter-1.pdf',
          x: 0,
          y: 0,
          fusion_rank: 0,
          round_indexes: [0],
          anchor_source: false,
          retrieval_source: true,
          cited: true,
        },
      ],
      missing_candidate_count: 0,
      provenance_available: true,
    })

    renderInWorkspace(<SemanticMapPage />, { route: '/semantic-map?query=query-1' })

    expect(await screen.findByRole('region', { name: '问答落点' })).toBeVisible()
    expect(screen.getByText(/来自 1 轮检索/)).toBeVisible()
    await waitFor(() => expect(screen.getByRole('button', { name: '模拟语义点' }).dataset.overlay).toContain('revision-1\u0000chunk-1'))
  })

  it.each([
    ['not_ready', '语义地图尚未生成', 'SEMANTIC_MAP_NOT_BUILT'],
    ['building', '语义地图正在生成', null],
    ['stale', '语义地图已过期', 'SOURCE_CHANGED'],
  ] as const)('renders the %s state without points', async (status, heading, reasonCode) => {
    vi.spyOn(studyApi, 'getSemanticMap').mockResolvedValue({
      course_id: 'course-1',
      status,
      version_id: status === 'not_ready' ? null : 'version-1',
      source_fingerprint: null,
      point_count: 0,
      bounds: null,
      algorithm: status === 'not_ready' ? null : 'umap',
      algorithm_version: status === 'not_ready' ? null : 'v2',
      parameters: {},
      random_seed: null,
      embedding_model_id: status === 'not_ready' ? null : 'model-1',
      embedding_provider: status === 'not_ready' ? null : 'provider',
      embedding_model: status === 'not_ready' ? null : 'embedding',
      dimensions: status === 'not_ready' ? null : 3,
      reason_code: reasonCode,
      points: [],
    })

    renderInWorkspace(<SemanticMapPage />)

    expect(await screen.findByRole('heading', { name: heading })).toBeVisible()
    expect(screen.queryByRole('button', { name: '模拟语义点' })).not.toBeInTheDocument()
  })

  it('requests a rebuild and explains queued build state', async () => {
    vi.spyOn(studyApi, 'getSemanticMap').mockResolvedValue({
      ...readyMap,
      build: {
        status: 'pending',
        action: 'rebuild',
        requested_source_generation: 4,
        attempt_count: 0,
        failure_code: null,
        updated_at: '2026-09-22T00:00:00Z',
      },
    })
    const rebuild = vi.spyOn(studyApi, 'requestSemanticMapRebuild').mockResolvedValue({
      status: 'pending',
      action: 'rebuild',
      requested_source_generation: 4,
      attempt_count: 0,
      failure_code: null,
      updated_at: '2026-09-22T00:00:00Z',
    })
    const { user } = renderInWorkspace(<SemanticMapPage />)

    expect(await screen.findByText('已排队等待重建')).toBeVisible()
    const button = screen.getByRole('button', { name: /重建进行中/ })
    expect(button).toBeDisabled()
    await user.click(screen.getByRole('button', { name: '模拟语义点' }))
    expect(rebuild).not.toHaveBeenCalled()
  })

  it('explains a failed rebuild instead of showing a raw code', async () => {
    vi.spyOn(studyApi, 'getSemanticMap').mockResolvedValue({
      course_id: 'course-1',
      status: 'not_ready',
      version_id: null,
      source_fingerprint: null,
      point_count: 0,
      bounds: null,
      algorithm: null,
      algorithm_version: null,
      parameters: {},
      random_seed: null,
      embedding_model_id: null,
      embedding_provider: null,
      embedding_model: null,
      dimensions: null,
      reason_code: 'SEMANTIC_MAP_NOT_BUILT',
      build: {
        status: 'failed',
        action: 'rebuild',
        requested_source_generation: 2,
        attempt_count: 3,
        failure_code: 'NO_ACTIVE_EMBEDDINGS',
        updated_at: '2026-09-22T00:00:00Z',
      },
      points: [],
    })

    renderInWorkspace(<SemanticMapPage />)

    expect(await screen.findByText('重建失败')).toBeVisible()
    expect(await screen.findByText(/没有可用的内容块向量/)).toBeVisible()
  })

  it('keeps polling a retrying build until it succeeds and prevents duplicate rebuilds', async () => {
    const build = {
      action: 'rebuild' as const,
      requested_source_generation: 4,
      attempt_count: 1,
      updated_at: '2026-09-22T00:00:00Z',
    }
    const getMap = vi.spyOn(studyApi, 'getSemanticMap')
      .mockResolvedValueOnce({ ...readyMap, build: { ...build, status: 'running' } })
      .mockResolvedValueOnce({ ...readyMap, build: { ...build, status: 'retry_wait' } })
      .mockResolvedValueOnce({ ...readyMap, build: { ...build, status: 'running', attempt_count: 2 } })
      .mockResolvedValue({ ...readyMap, build: { ...build, status: 'succeeded', attempt_count: 2 } })
    vi.useFakeTimers()
    const { unmount } = renderInWorkspace(<SemanticMapPage />)
    try {
      await act(async () => { await vi.advanceTimersByTimeAsync(1) })
      expect(screen.getByText('正在重建地图')).toBeVisible()
      await act(async () => { await vi.advanceTimersByTimeAsync(4_100) })
      expect(screen.getByText('重建失败，等待重试')).toBeVisible()
      expect(screen.getByRole('button', { name: '重建进行中' })).toBeDisabled()
      await act(async () => { await vi.advanceTimersByTimeAsync(4_100) })
      expect(screen.getByText('正在重建地图')).toBeVisible()
      await act(async () => { await vi.advanceTimersByTimeAsync(4_100) })
      expect(screen.getByText('上次重建已完成')).toBeVisible()
      expect(screen.getByRole('button', { name: '重新生成地图' })).toBeEnabled()
      expect(getMap).toHaveBeenCalledTimes(4)
      await act(async () => { await vi.advanceTimersByTimeAsync(8_100) })
      expect(getMap).toHaveBeenCalledTimes(4)
    } finally {
      unmount()
      vi.useRealTimers()
    }
  })

  it('explains uninitialized source state instead of a generic empty map', async () => {
    vi.spyOn(studyApi, 'getSemanticMap').mockResolvedValue({
      course_id: 'course-1',
      status: 'not_ready',
      version_id: null,
      source_fingerprint: null,
      point_count: 0,
      bounds: null,
      algorithm: null,
      algorithm_version: null,
      parameters: {},
      random_seed: null,
      embedding_model_id: null,
      embedding_provider: null,
      embedding_model: null,
      dimensions: null,
      reason_code: 'SOURCE_STATE_INITIALIZATION_REQUIRED',
      points: [],
    })

    renderInWorkspace(<SemanticMapPage />)

    expect(await screen.findByText(/还没有登记语义资料版本/)).toBeVisible()
  })
})
