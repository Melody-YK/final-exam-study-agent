import type { KnowledgeGraphResponse } from './knowledgeGraphApi'

export type NodeSizeTier = 'major' | 'standard' | 'minor'

export type LayoutNode = {
  id: string
  x: number
  y: number
  sizeTier: NodeSizeTier
}

export type LayoutCluster = {
  documentNodeId: string | null
  label: string
  headerX: number
  headerY: number
  x: number
  y: number
  width: number
  height: number
  conceptNodeIds: string[]
}

export type GraphLayout = {
  nodes: LayoutNode[]
  clusters: LayoutCluster[]
}

// Pill-sized nodes: the canvas reads as a map only when many objects fit at once, so the
// footprint stays small enough for legible 10px labels and nothing smaller.
export const CARD_WIDTH = 104
export const CARD_HEIGHT = 24
export const COURSE_WIDTH = 118
export const COURSE_HEIGHT = 24
export const CLUSTER_PADDING = 9
export const CLUSTER_COLUMN_GAP = 9
export const CLUSTER_ROW_GAP = 5
export const CLUSTER_GAP_X = 12
export const CLUSTER_GAP_Y = 12
export const MAX_CLUSTER_COLUMNS = 4
// Matches the concept-map canvas aspect (roughly 1320x770). A target that differs wastes one
// axis and makes fitView zoom further out than the labels can survive.
export const CLUSTER_ROW_ASPECT = 1.5
export const UNASSIGNED_CLUSTER_LABEL = '未归属资料'

// The header slot is one card tall so a document card and a cluster label can swap places
// without moving the concepts underneath.
const CLUSTER_HEADER_HEIGHT = CARD_HEIGHT
const MAJOR_TIER_RATIO = 0.25
const MINOR_TIER_RATIO = 0.75
const COURSE_GAP_Y = 44

// The projection emits one mention edge per concept into its strongest document ahead of
// every weaker mention, so the first mention edge is the concept's primary document.
export function primaryDocumentByConcept(graph: KnowledgeGraphResponse): Map<string, string> {
  const documentNodeIdByDocumentId = new Map<string, string>()
  for (const node of graph.nodes) {
    if (node.kind === 'document' && node.document_id) {
      documentNodeIdByDocumentId.set(node.document_id, node.id)
    }
  }

  const primary = new Map<string, string>()
  for (const edge of graph.edges) {
    if (edge.kind !== 'mentions' || primary.has(edge.target)) continue
    primary.set(edge.target, edge.source)
  }
  for (const node of graph.nodes) {
    if (node.kind !== 'concept' || primary.has(node.id)) continue
    const documentId = node.occurrences?.[0]?.document_id
    const documentNodeId = documentId ? documentNodeIdByDocumentId.get(documentId) : undefined
    if (documentNodeId) primary.set(node.id, documentNodeId)
  }
  return primary
}

export function conceptSizeTier(rank: number, total: number): NodeSizeTier {
  if (total <= 0) return 'standard'
  const ratio = rank / total
  if (ratio < MAJOR_TIER_RATIO) return 'major'
  if (ratio >= MINOR_TIER_RATIO) return 'minor'
  return 'standard'
}

type ClusterSpec = {
  documentNodeId: string | null
  label: string
  conceptNodeIds: string[]
}

type SizedCluster = ClusterSpec & {
  columns: number
  width: number
  height: number
}

function clusterSize(conceptCount: number): { columns: number; width: number; height: number } {
  // Square-ish clusters: a one-pill-tall shelf makes the packed grid much wider than it is
  // tall, so fitView ends up width-bound and wastes the canvas height. A balanced block keeps
  // the grid close to the canvas aspect, where the labels render largest.
  const columns = Math.min(MAX_CLUSTER_COLUMNS, Math.max(1, Math.ceil(Math.sqrt(conceptCount))))
  const rows = columns > 0 ? Math.ceil(conceptCount / columns) : 0
  return {
    columns,
    width: CLUSTER_PADDING * 2 + Math.max(1, columns) * CARD_WIDTH + Math.max(0, columns - 1) * CLUSTER_COLUMN_GAP,
    height:
      CLUSTER_PADDING * 2 + CLUSTER_HEADER_HEIGHT + (rows > 0 ? rows * CARD_HEIGHT + (rows - 1) * CLUSTER_ROW_GAP : 0),
  }
}

function groupConceptsByPrimaryDocument(graph: KnowledgeGraphResponse): ClusterSpec[] {
  const primary = primaryDocumentByConcept(graph)
  const conceptsByDocument = new Map<string, string[]>()
  const placed = new Set<string>()
  for (const node of graph.nodes) {
    if (node.kind !== 'concept') continue
    const documentNodeId = primary.get(node.id)
    if (!documentNodeId) continue
    const bucket = conceptsByDocument.get(documentNodeId)
    if (bucket) bucket.push(node.id)
    else conceptsByDocument.set(documentNodeId, [node.id])
    placed.add(node.id)
  }

  // graph.nodes preserves the backend document rank, so cluster order stays stable.
  const specs: ClusterSpec[] = []
  for (const node of graph.nodes) {
    if (node.kind !== 'document') continue
    specs.push({
      documentNodeId: node.id,
      label: node.label,
      conceptNodeIds: conceptsByDocument.get(node.id) ?? [],
    })
  }

  const leftover = graph.nodes.filter((node) => node.kind === 'concept' && !placed.has(node.id)).map((node) => node.id)
  if (leftover.length > 0) {
    specs.push({ documentNodeId: null, label: UNASSIGNED_CLUSTER_LABEL, conceptNodeIds: leftover })
  }
  return specs
}

function packClusters(clusters: SizedCluster[]): SizedCluster[][] {
  const totalArea = clusters.reduce(
    (sum, cluster) => sum + (cluster.width + CLUSTER_GAP_X) * (cluster.height + CLUSTER_GAP_Y),
    0,
  )
  const targetRowWidth = Math.ceil(Math.sqrt(totalArea) * CLUSTER_ROW_ASPECT)

  const rows: SizedCluster[][] = []
  let currentRow: SizedCluster[] = []
  let currentRowWidth = 0
  for (const cluster of clusters) {
    const additional = currentRow.length === 0 ? cluster.width : cluster.width + CLUSTER_GAP_X
    if (currentRow.length > 0 && currentRowWidth + additional > targetRowWidth) {
      rows.push(currentRow)
      currentRow = []
      currentRowWidth = 0
    }
    currentRow.push(cluster)
    currentRowWidth += additional
  }
  if (currentRow.length > 0) rows.push(currentRow)
  return rows
}

export function buildGraphLayout(graph: KnowledgeGraphResponse): GraphLayout {
  const course = graph.nodes.find((node) => node.kind === 'course')
  // Concept nodes arrive ranked by frequency, so global rank keeps a concept's tier stable
  // no matter which cluster ends up holding it.
  const conceptRankById = new Map<string, number>()
  graph.nodes.forEach((node) => {
    if (node.kind === 'concept') conceptRankById.set(node.id, conceptRankById.size)
  })
  const sizedClusters: SizedCluster[] = groupConceptsByPrimaryDocument(graph).map((spec) => ({
    ...spec,
    ...clusterSize(spec.conceptNodeIds.length),
  }))
  const rows = packClusters(sizedClusters)

  const rowWidths = rows.map((row) =>
    row.reduce((sum, cluster, index) => sum + cluster.width + (index > 0 ? CLUSTER_GAP_X : 0), 0),
  )
  const gridWidth = rowWidths.reduce((widest, width) => Math.max(widest, width), 0)
  const nodes: LayoutNode[] = []
  const clusters: LayoutCluster[] = []

  if (course) {
    nodes.push({
      id: course.id,
      x: gridWidth > 0 ? (gridWidth - COURSE_WIDTH) / 2 : 0,
      y: 0,
      sizeTier: 'standard',
    })
  }

  let rowY = course ? COURSE_HEIGHT + COURSE_GAP_Y : 0
  rows.forEach((row, rowIndex) => {
    const rowHeight = row.reduce((tallest, cluster) => Math.max(tallest, cluster.height), 0)
    const rowOffsetX = (gridWidth - (rowWidths[rowIndex] ?? 0)) / 2
    let columnX = rowOffsetX
    for (const cluster of row) {
      const headerY = rowY + CLUSTER_PADDING
      const conceptsY = headerY + CLUSTER_HEADER_HEIGHT + CLUSTER_ROW_GAP
      if (cluster.documentNodeId) {
        nodes.push({
          id: cluster.documentNodeId,
          x: columnX + CLUSTER_PADDING,
          y: headerY,
          sizeTier: 'standard',
        })
      }
      cluster.conceptNodeIds.forEach((conceptNodeId, indexInCluster) => {
        nodes.push({
          id: conceptNodeId,
          x: columnX + CLUSTER_PADDING + (indexInCluster % cluster.columns) * (CARD_WIDTH + CLUSTER_COLUMN_GAP),
          y: conceptsY + Math.floor(indexInCluster / cluster.columns) * (CARD_HEIGHT + CLUSTER_ROW_GAP),
          sizeTier: conceptSizeTier(conceptRankById.get(conceptNodeId) ?? 0, conceptRankById.size),
        })
      })
      clusters.push({
        documentNodeId: cluster.documentNodeId,
        label: cluster.label,
        headerX: columnX + CLUSTER_PADDING,
        headerY,
        x: columnX,
        y: rowY,
        width: cluster.width,
        height: cluster.height,
        conceptNodeIds: [...cluster.conceptNodeIds],
      })
      columnX += cluster.width + CLUSTER_GAP_X
    }
    rowY += rowHeight + CLUSTER_GAP_Y
  })

  return { nodes, clusters }
}
