import { OrthographicView } from '@deck.gl/core'
import { ScatterplotLayer } from '@deck.gl/layers'
import DeckGL from '@deck.gl/react'
import { useMemo, useRef } from 'react'

import type { SemanticMapBounds, SemanticMapPoint } from '../../api/types'

export type DocumentColor = readonly [number, number, number]

interface SemanticMapDeckProps {
  bounds?: SemanticMapBounds | null
  colors: ReadonlyMap<string, DocumentColor>
  /** Composite revision/chunk keys highlighted as retrieval-overlay candidates. */
  overlayChunkIds?: ReadonlySet<string>
  onHover: (point: SemanticMapPoint | null) => void
  onReady?: () => void
  onSelect: (point: SemanticMapPoint) => void
  points: SemanticMapPoint[]
  /** Chunks highlighted as search matches. */
  searchMatchIds?: ReadonlySet<string>
  selectedChunkId?: string
}

const FALLBACK_COLOR: DocumentColor = [104, 116, 132]
const DIMMED_FILL_ALPHA = 70
const NORMAL_FILL_ALPHA = 205
const OVERLAY_COLOR: [number, number, number, number] = [234, 88, 12, 235]
const SEARCH_COLOR: [number, number, number, number] = [13, 148, 136, 235]

export function SemanticMapDeck({
  bounds,
  colors,
  onHover,
  onReady,
  onSelect,
  points,
  overlayChunkIds,
  searchMatchIds,
  selectedChunkId,
}: SemanticMapDeckProps) {
  const readyRef = useRef(false)
  const initialViewState = useMemo(() => {
    if (!bounds) return { target: [0, 0, 0] as [number, number, number], zoom: 0 }
    const centerX = (bounds.min_x + bounds.max_x) / 2
    const centerY = (bounds.min_y + bounds.max_y) / 2
    const span = Math.max(bounds.max_x - bounds.min_x, bounds.max_y - bounds.min_y, 1)
    return {
      target: [centerX, centerY, 0] as [number, number, number],
      zoom: Math.max(-4, Math.min(4, Math.log2(640 / span))),
    }
  }, [bounds])
  const layers = [
    new ScatterplotLayer<SemanticMapPoint>({
      id: 'semantic-map-points',
      data: points,
      pickable: true,
      getPosition: (point) => [point.x, point.y],
      getRadius: (point) => {
        const key = pointKey(point)
        if (point.chunk_id === selectedChunkId) return 9
        if (overlayChunkIds?.has(pointKey(point))) return 8
        if (searchMatchIds?.has(key)) return 7
        return 5
      },
      radiusMinPixels: 3,
      radiusMaxPixels: 12,
      getFillColor: (point) => {
        if (overlayChunkIds?.has(pointKey(point))) return OVERLAY_COLOR
        if (searchMatchIds?.has(pointKey(point))) return SEARCH_COLOR
        const dimmed =
          (searchMatchIds !== undefined && searchMatchIds.size > 0) ||
          (overlayChunkIds !== undefined && overlayChunkIds.size > 0)
        const base = colors.get(point.document_id) ?? FALLBACK_COLOR
        return [base[0], base[1], base[2], dimmed ? DIMMED_FILL_ALPHA : NORMAL_FILL_ALPHA]
      },
      getLineColor: (point) => (point.chunk_id === selectedChunkId ? [255, 255, 255, 255] : [30, 41, 59, 145]),
      lineWidthMinPixels: 1,
      stroked: true,
      onHover: ({ object }) => onHover(object ?? null),
      onClick: ({ object }) => {
        if (object) onSelect(object)
      },
      updateTriggers: {
        getFillColor: [colors, searchMatchIds, overlayChunkIds],
        getLineColor: [selectedChunkId],
        getRadius: [selectedChunkId, searchMatchIds, overlayChunkIds],
      },
    }),
  ]

  return (
    <DeckGL
      controller
      initialViewState={initialViewState}
      layers={layers}
      onAfterRender={() => {
        if (!readyRef.current) {
          readyRef.current = true
          onReady?.()
        }
      }}
      views={new OrthographicView({ id: 'semantic-map' })}
    />
  )
}

function pointKey(point: SemanticMapPoint): string {
  return `${point.revision_id}\u0000${point.chunk_id}`
}
