import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CircleDot, Eraser, Focus, Map as MapIcon, RefreshCw, ScanSearch, Search } from 'lucide-react'
import { lazy, Suspense, useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router'

import { studyApi } from '../../api/client'
import type { QueryOverlay, SemanticMapBuild, SemanticMapPoint, SourcePreview } from '../../api/types'
import { useWorkspace } from '../../app/WorkspaceContext'
import { ErrorNotice } from '../../components/ui/ErrorNotice'
import { PageHeader } from '../../components/ui/PageHeader'
import { SourceViewer } from '../source-viewer/SourceViewer'
import { validateSemanticMapResponse } from './semanticMapApi'
import type { DocumentColor } from './SemanticMapDeck'
import './semantic-map.css'

const LazySemanticMapDeck = lazy(async () => {
  const module = await import('./SemanticMapDeck')
  return { default: module.SemanticMapDeck }
})

const DOCUMENT_COLORS: readonly DocumentColor[] = [
  [37, 99, 235],
  [5, 150, 105],
  [217, 119, 6],
  [147, 51, 234],
  [220, 38, 38],
  [8, 145, 178],
  [190, 24, 93],
  [101, 84, 192],
]

const BUILD_LABELS: Record<string, string> = {
  pending: '已排队等待重建',
  running: '正在重建地图',
  retry_wait: '重建失败，等待重试',
  succeeded: '上次重建已完成',
  stale: '重建已作废（资料在此期间发生变化）',
  failed: '重建失败',
  cancelled: '重建已取消',
}

const BUILD_HINTS: Record<string, string> = {
  NO_EMBEDDING_MODEL: '当前课程还没有可用的向量模型，请先完成资料索引。',
  NO_ACTIVE_EMBEDDINGS: '当前课程没有可用的内容块向量，请先完成资料索引。',
  INCOMPLETE_EMBEDDINGS: '部分内容块缺少向量，地图不会展示不完整的结果。',
  MALFORMED_EMBEDDING: '检测到无效向量，已停止展示以保证结果可信。',
  SOURCE_CHANGED: '资料在重建期间发生变化，该次重建已自动作废。',
  SUPERSEDED_BY_NEWER_SOURCE: '已有更新的资料变化，旧任务被取代。',
}

const MAX_SELECTION = 100
const ACTIVE_BUILD_STATUSES = new Set(['pending', 'running', 'retry_wait'])

interface SelectionState {
  ids: ReadonlySet<string>
}

const emptySelection: SelectionState = { ids: new Set() }

function selectionKey(revisionId: string, chunkId: string): string {
  return `${revisionId}\u0000${chunkId}`
}

export function SemanticMapPage() {
  const { courseId } = useWorkspace()
  const queryClient = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const [overlayQueryId] = useState(() => searchParams.get('query'))
  const [selected, setSelected] = useState<SemanticMapPoint | null>(null)
  const [hovered, setHovered] = useState<SemanticMapPoint | null>(null)
  const [readyRendererKey, setReadyRendererKey] = useState<string | null>(null)
  const [preview, setPreview] = useState<SourcePreview | null>(null)
  const [selection, setSelection] = useState<SelectionState>(emptySelection)
  const [searchInput, setSearchInput] = useState('')
  const [documentFilter, setDocumentFilter] = useState<string | null>(null)
  const [activeSearch, setActiveSearch] = useState('')
  const mapQuery = useQuery({
    queryKey: ['semantic-map', courseId],
    queryFn: async () => validateSemanticMapResponse(await studyApi.getSemanticMap(courseId)),
    retry: false,
    refetchInterval: (query) => {
      const build = query.state.data?.build
      return build && ACTIVE_BUILD_STATUSES.has(build.status) ? 4000 : false
    },
  })
  const rebuildMutation = useMutation({
    mutationFn: () => studyApi.requestSemanticMapRebuild(courseId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['semantic-map', courseId] })
    },
  })
  const previewMutation = useMutation({
    mutationFn: (point: SemanticMapPoint) =>
      studyApi.getKnowledgeGraphSourcePreview(courseId, point.revision_id, point.chunk_id),
    onSuccess: setPreview,
  })
  const overlayQuery = useQuery({
    queryKey: ['semantic-map-overlay', courseId, overlayQueryId],
    queryFn: () => studyApi.getSemanticMapQueryOverlay(courseId, overlayQueryId ?? ''),
    enabled: overlayQueryId !== null,
    retry: false,
  })
  // Retrieval overlays deep-linked from QA are one-shot: once shown, drop the
  // query id from the URL so a manual reload shows the plain map, not the overlay.
  useEffect(() => {
    if (overlayQueryId !== null && overlayQuery.isSuccess) {
      const next = new URLSearchParams(searchParams)
      next.delete('query')
      setSearchParams(next, { replace: true })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [overlayQueryId, overlayQuery.isSuccess])

  const points = useMemo(() => mapQuery.data?.points ?? [], [mapQuery.data?.points])
  const rendererKey = `${mapQuery.data?.version_id ?? 'none'}:${documentFilter ?? 'all'}`
  const rendererReady = readyRendererKey === rendererKey
  const documentEntries = useMemo(() => {
    const byId = new globalThis.Map<string, string>()
    for (const point of points) byId.set(point.document_id, point.document_name)
    return [...byId.entries()].sort(([left], [right]) => left.localeCompare(right))
  }, [points])
  const colors = useMemo(() => {
    const palette = new globalThis.Map<string, DocumentColor>()
    documentEntries.forEach(([id], index) => {
      palette.set(id, DOCUMENT_COLORS[index % DOCUMENT_COLORS.length] ?? DOCUMENT_COLORS[0]!)
    })
    return palette
  }, [documentEntries])

  const searchQuery = useQuery({
    queryKey: ['semantic-map-search', courseId, activeSearch, documentFilter],
    queryFn: () =>
      studyApi.searchSemanticMap(courseId, {
        query: activeSearch,
        limit: 200,
        ...(documentFilter ? { document_id: documentFilter } : {}),
      }),
    enabled: activeSearch.length > 0,
    staleTime: 30_000,
  })
  const searchMatchIds = useMemo(() => {
    const ids = new Set<string>()
    for (const match of searchQuery.data?.matches ?? []) {
      ids.add(selectionKey(match.revision_id, match.chunk_id))
    }
    return ids
  }, [searchQuery.data?.matches])

  const overlay = overlayQuery.data ?? null
  const showOverlay = overlayQueryId !== null
  const overlayLoading = overlayQuery.isPending
  const overlayError = overlayQuery.error
  const overlayPoints = useMemo(() => {
    if (!overlay) return []
    const byKey = new globalThis.Map(
      points.map((point) => [selectionKey(point.revision_id, point.chunk_id), point]),
    )
    return (overlay.candidates ?? [])
      .map((candidate) => byKey.get(selectionKey(candidate.revision_id, candidate.chunk_id)))
      .filter((point): point is SemanticMapPoint => point !== undefined)
  }, [overlay, points])
  const overlayChunkIds = useMemo(
    () => new Set(overlayPoints.map((point) => selectionKey(point.revision_id, point.chunk_id))),
    [overlayPoints],
  )

  const visiblePoints = useMemo(() => {
    if (documentFilter === null) return points
    return points.filter((point) => point.document_id === documentFilter)
  }, [points, documentFilter])
  const hiddenSelectionCount = useMemo(() => {
    let count = 0
    for (const point of points) {
      if (selection.ids.has(selectionKey(point.revision_id, point.chunk_id)) && !visiblePoints.includes(point)) {
        count += 1
      }
    }
    return count
  }, [points, selection.ids, visiblePoints])

  const toggleSelect = (point: SemanticMapPoint) => {
    const key = selectionKey(point.revision_id, point.chunk_id)
    setSelection((current) => {
      const ids = new Set(current.ids)
      if (ids.has(key)) {
        ids.delete(key)
      } else if (ids.size < MAX_SELECTION) {
        ids.add(key)
      }
      return { ids }
    })
    setSelected(point)
  }

  const submitSearch = (event: React.FormEvent) => {
    event.preventDefault()
    setActiveSearch(searchInput.trim())
  }
  const clearSearch = () => {
    setSearchInput('')
    setActiveSearch('')
  }

  const searchRunning = searchQuery.isFetching

  return (
    <div className="page page--semantic-map">
      <PageHeader
        kicker="Embedding projection"
        meta="二维距离用于观察局部语义邻域，不代表精确相似度或主题标签。"
        title="课程语义地图"
      />
      <BuildStatus
        build={mapQuery.data?.build ?? null}
        error={rebuildMutation.error}
        onRebuild={() => rebuildMutation.mutate()}
        pending={rebuildMutation.isPending}
      />
      {mapQuery.isLoading ? (
        <section className="loading-state" role="status">
          <span className="loading-state__spinner" />
          <p>正在读取语义地图…</p>
        </section>
      ) : mapQuery.isError ? (
        <ErrorNotice error={mapQuery.error} onRetry={() => void mapQuery.refetch()} title="语义地图读取失败" />
      ) : mapQuery.data?.status === 'stale' ? (
        <MapState
          detail={reasonDetail(mapQuery.data.reason_code, '活动资料或向量已经变化，旧地图不会展示。请重新生成地图。')}
          title="语义地图已过期"
        />
      ) : mapQuery.data?.status === 'building' ? (
        <MapState detail="投影尚未发布，完成后再刷新此页。" title="语义地图正在生成" />
      ) : mapQuery.data?.status === 'not_ready' ? (
        <MapState
          detail={reasonDetail(mapQuery.data.reason_code, '先在资料页准备好文档，再运行离线语义地图生成命令。')}
          title="语义地图尚未生成"
        />
      ) : points.length === 0 ? (
        <MapState detail="当前活动资料没有可展示的语义点。" title="暂无语义点" />
      ) : (
        <section className="semantic-map-layout" aria-label="课程语义地图">
          <div className="semantic-map-panel">
            <form className="semantic-map-searchbar" onSubmit={submitSearch}>
              <label className="sr-only" htmlFor="semantic-map-search-input">
                搜索内容块
              </label>
              <input
                id="semantic-map-search-input"
                maxLength={120}
                onChange={(event) => setSearchInput(event.target.value)}
                placeholder="在资料中搜索…"
                type="search"
                value={searchInput}
              />
              <button aria-label="搜索" className="button button--small" type="submit">
                <Search aria-hidden="true" size={15} />
                搜索
              </button>
              {activeSearch ? (
                <button className="button button--small" onClick={clearSearch} type="button">
                  <Eraser aria-hidden="true" size={15} />
                  清除
                </button>
              ) : null}
            </form>
            <div className="semantic-map-toolbar">
              <span>
                <ScanSearch aria-hidden="true" size={16} />
                {visiblePoints.length} / {points.length} 个内容块 · {documentEntries.length} 份资料
                {selection.ids.size > 0 ? ` · 已选 ${selection.ids.size}` : ''}
              </span>
              <span title="可滚轮缩放、拖动平移；点击选择点">
                <Focus aria-hidden="true" size={16} />
                拖动与缩放
              </span>
            </div>
            <div
              aria-label="语义地图画布"
              className="semantic-map-canvas"
              data-renderer-ready={rendererReady ? 'true' : 'false'}
            >
              <Suspense fallback={<div className="semantic-map-loading">正在加载地图渲染器…</div>}>
                <LazySemanticMapDeck
                  key={rendererKey}
                  bounds={mapQuery.data?.bounds ?? null}
                  colors={colors}
                  onHover={setHovered}
                  onReady={() => setReadyRendererKey(rendererKey)}
                  onSelect={toggleSelect}
                  overlayChunkIds={overlayChunkIds}
                  points={visiblePoints}
                  searchMatchIds={searchMatchIds}
                  selectedChunkId={selected?.chunk_id}
                />
              </Suspense>
              {hovered ? <PointTooltip point={hovered} /> : null}
            </div>
            {documentEntries.length > 1 ? (
              <ul aria-label="资料颜色图例" className="semantic-map-legend">
                <li>
                  <button
                    aria-pressed={documentFilter === null}
                    className={documentFilter === null ? 'semantic-map-filter is-active' : 'semantic-map-filter'}
                    onClick={() => setDocumentFilter(null)}
                    type="button"
                  >
                    全部
                  </button>
                </li>
                {documentEntries.map(([id, name]) => (
                  <li key={id}>
                    <button
                      aria-pressed={documentFilter === id}
                      className={documentFilter === id ? 'semantic-map-filter is-active' : 'semantic-map-filter'}
                      onClick={() => setDocumentFilter((current) => (current === id ? null : id))}
                      type="button"
                    >
                      <span
                        aria-hidden="true"
                        style={{
                          backgroundColor: colorCss(colors.get(id) ?? DOCUMENT_COLORS[0]!),
                        }}
                      />
                      {name}
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <ul aria-label="资料颜色图例" className="semantic-map-legend">
                {documentEntries.map(([id, name]) => (
                  <li key={id}>
                    <span
                      aria-hidden="true"
                      style={{
                        backgroundColor: colorCss(colors.get(id) ?? DOCUMENT_COLORS[0]!),
                      }}
                    />
                    {name}
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div className="semantic-map-side">
            <PointDetails
              onOpenSource={(point) => previewMutation.mutate(point)}
              point={selected}
              previewError={previewMutation.error}
              previewLoading={previewMutation.isPending}
            />
            <SelectionSummary
              hiddenCount={hiddenSelectionCount}
              onClear={() => setSelection(emptySelection)}
              points={points}
              selection={selection}
            />
            {showOverlay ? (
              <OverlaySummary error={overlayError} loading={overlayLoading} overlay={overlay} />
            ) : null}
            {activeSearch ? (
              <SearchSummary
                loading={searchRunning}
                result={searchQuery.data ?? null}
                onPick={(match) => {
                  const point = visiblePoints.find(
                    (candidate) =>
                      candidate.revision_id === match.revision_id && candidate.chunk_id === match.chunk_id,
                  )
                  if (point) setSelected(point)
                }}
              />
            ) : null}
          </div>
        </section>
      )}
      <SourceViewer onClose={() => setPreview(null)} source={preview} />
    </div>
  )
}

function MapState({ title, detail }: { title: string; detail: string }) {
  return (
    <section className="empty-state">
      <MapIcon aria-hidden="true" size={28} />
      <h3>{title}</h3>
      <p>{detail}</p>
      <Link className="button" to="/">
        返回资料页
      </Link>
    </section>
  )
}

function BuildStatus({
  build,
  error,
  onRebuild,
  pending,
}: {
  build: SemanticMapBuild | null
  error: unknown
  onRebuild: () => void
  pending: boolean
}) {
  const running = build !== null && ACTIVE_BUILD_STATUSES.has(build.status)
  const label = build ? (BUILD_LABELS[build.status] ?? build.status) : '尚未请求重建'
  const hint = build?.failure_code ? BUILD_HINTS[build.failure_code] : undefined
  return (
    <section aria-label="语义地图构建状态" className="semantic-map-build">
      <div>
        <p className="section-kicker">构建状态</p>
        <strong>{label}</strong>
        {build ? (
          <span>{`第 ${build.requested_source_generation} 代资料源 · 尝试 ${build.attempt_count} 次`}</span>
        ) : null}
        {hint ? <p>{hint}</p> : null}
      </div>
      <button className="button" disabled={pending || running} onClick={onRebuild} type="button">
        <RefreshCw aria-hidden="true" size={15} />
        {pending ? '正在提交…' : running ? '重建进行中' : '重新生成地图'}
      </button>
      {error ? <ErrorNotice error={error} title="无法请求重建" /> : null}
    </section>
  )
}

function SearchSummary({
  loading,
  result,
  onPick,
}: {
  loading: boolean
  result: {
    total: number
    truncated: boolean
    matches?: readonly unknown[]
  } | null
  onPick: (match: {
    chunk_id: string
    revision_id: string
    document_name: string
    page_ordinal: number
  }) => void
}) {
  if (loading) return <p className="semantic-map-side__status">正在搜索…</p>
  if (!result) return null
  const matches = result.matches ?? []
  return (
    <section aria-label="搜索结果" className="semantic-map-side__section">
      <p className="section-kicker">搜索结果</p>
      <p>
        {result.total} 个匹配
        {result.truncated ? '（仅显示前 200 个）' : ''}
      </p>
      <ul className="semantic-map-result-list">
        {matches.slice(0, 12).map((raw) => {
          const match = raw as {
            chunk_id: string
            revision_id: string
            document_name: string
            page_ordinal: number
          }
          return (
            <li key={match.chunk_id}>
              <button onClick={() => onPick(match)} type="button">
                {match.document_name} · 第 {match.page_ordinal} 页
              </button>
            </li>
          )
        })}
      </ul>
    </section>
  )
}

function SelectionSummary({
  selection,
  points,
  hiddenCount,
  onClear,
}: {
  selection: SelectionState
  points: readonly SemanticMapPoint[]
  hiddenCount: number
  onClear: () => void
}) {
  if (selection.ids.size === 0) return null
  const selected = points.filter((point) => selection.ids.has(selectionKey(point.revision_id, point.chunk_id)))
  const documents = new Set(selected.map((point) => point.document_name))
  return (
    <section aria-label="已选内容块" className="semantic-map-side__section">
      <p className="section-kicker">已选 {selection.ids.size} 个内容块</p>
      <p>
        覆盖 {documents.size} 份资料
        {hiddenCount > 0 ? `；${hiddenCount} 个被筛选隐藏` : ''}
      </p>
      <button className="button button--small" onClick={onClear} type="button">
        <CircleDot aria-hidden="true" size={14} />
        清除选择
      </button>
    </section>
  )
}

function OverlaySummary({
  overlay,
  loading,
  error,
}: {
  overlay: QueryOverlay | null
  loading: boolean
  error: unknown
}) {
  if (loading) return <p className="semantic-map-side__status">正在读取问答落点…</p>
  if (error) return <ErrorNotice error={error} title="问答落点读取失败" />
  if (!overlay) return null
  const candidates = overlay.candidates ?? []
  const cited = candidates.filter((candidate) => candidate.cited).length
  return (
    <section aria-label="问答落点" className="semantic-map-side__section">
      <p className="section-kicker">问答落点</p>
      <p>
        {candidates.length} 个候选 · {cited} 个被引用
        {overlay.missing_candidate_count > 0 ? ` · ${overlay.missing_candidate_count} 个已失效` : ''}
      </p>
      <p className="semantic-map-side__note">
        {overlay.provenance_available
          ? `来自 ${(overlay.rounds ?? []).length} 轮检索的最终融合结果。`
          : '该问答产生于多轮溯源记录之前，仅显示最终融合结果。'}
      </p>
    </section>
  )
}

function PointTooltip({ point }: { point: SemanticMapPoint }) {
  return (
    <div className="semantic-map-tooltip" role="tooltip">
      <strong>{point.document_name}</strong>
      <span>{locator(point)}</span>
      <p>{point.excerpt}</p>
    </div>
  )
}

function PointDetails({
  point,
  onOpenSource,
  previewError,
  previewLoading,
}: {
  point: SemanticMapPoint | null
  onOpenSource: (point: SemanticMapPoint) => void
  previewError: unknown
  previewLoading: boolean
}) {
  return (
    <aside aria-label="语义点详情" className="semantic-map-details">
      {point ? (
        <>
          <p className="section-kicker">选中内容块</p>
          <h3>{point.document_name}</h3>
          <p className="semantic-map-details__locator">{locator(point)}</p>
          <blockquote>{point.excerpt}</blockquote>
          <button
            className="button button--primary"
            disabled={previewLoading}
            onClick={() => onOpenSource(point)}
            type="button"
          >
            {previewLoading ? '正在读取原文…' : '查看原文'}
          </button>
          {previewError ? <ErrorNotice error={previewError} title="来源读取失败" /> : null}
        </>
      ) : (
        <>
          <p className="section-kicker">内容块详情</p>
          <h3>选择地图中的点</h3>
          <p>点击或轻触一个点，查看所属资料、定位摘要和授权后的原文。</p>
        </>
      )}
    </aside>
  )
}

function locator(point: SemanticMapPoint): string {
  const section = point.section_path?.filter(Boolean).join(' / ')
  const ordinal = point.locator_kind === 'slide' ? `第 ${point.page_ordinal} 张` : `第 ${point.page_ordinal} 页`
  return section ? `${ordinal} · ${section}` : ordinal
}

const REASON_DETAILS: Record<string, string> = {
  SOURCE_STATE_INITIALIZATION_REQUIRED: '这门课程还没有登记语义资料版本。运行一次语义地图生成命令即可完成初始化。',
  SEMANTIC_MAP_NOT_BUILT: '资料源已经登记，但还没有生成过语义地图。',
  NO_ACTIVE_EMBEDDINGS: '当前课程没有可用的内容块向量，请先完成资料索引。',
  INCOMPLETE_EMBEDDINGS: '部分内容块缺少向量，地图不会展示不完整的结果。',
  MALFORMED_EMBEDDING: '检测到无效向量，已停止展示以保证结果可信。',
  SOURCE_CHANGED: '活动资料或向量已经变化，需要重新生成地图。',
}

function reasonDetail(reasonCode: string | null | undefined, fallback: string): string {
  if (!reasonCode) return fallback
  return REASON_DETAILS[reasonCode] ?? fallback
}

function colorCss(color: DocumentColor): string {
  return `rgb(${color[0]} ${color[1]} ${color[2]})`
}
