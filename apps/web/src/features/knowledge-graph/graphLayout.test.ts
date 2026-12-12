import { describe, expect, it } from 'vitest'

import type { KnowledgeGraphEdge, KnowledgeGraphNode, KnowledgeGraphResponse } from './knowledgeGraphApi'
import {
  CARD_HEIGHT,
  CARD_WIDTH,
  CLUSTER_COLUMN_GAP,
  CLUSTER_PADDING,
  CLUSTER_ROW_GAP,
  COURSE_HEIGHT,
  COURSE_WIDTH,
  UNASSIGNED_CLUSTER_LABEL,
  buildGraphLayout,
  conceptSizeTier,
  primaryDocumentByConcept,
  type LayoutCluster,
} from './graphLayout'

function courseNode(): KnowledgeGraphNode {
  return { id: 'course:course-1', kind: 'course', label: '操作系统', occurrences_truncated: false }
}

function documentNode(id: string, label: string): KnowledgeGraphNode {
  return {
    id: `document:${id}`,
    kind: 'document',
    label,
    document_id: id,
    revision_id: `revision-${id}`,
    page_count: 4,
    occurrences_truncated: false,
  }
}

function conceptNode(id: string, frequency: number, occurrenceDocumentIds: string[] = []): KnowledgeGraphNode {
  return {
    id: `concept:${id}`,
    kind: 'concept',
    label: id,
    frequency,
    document_count: occurrenceDocumentIds.length,
    occurrence_count: occurrenceDocumentIds.length,
    occurrences: occurrenceDocumentIds.map((documentId, index) => ({
      document_id: documentId,
      document_name: `${documentId}.pdf`,
      revision_id: `revision-${documentId}`,
      chunk_id: `${documentId}:chunk:${index}`,
      locator_kind: 'page' as const,
      page_ordinal: index + 1,
      chunk_ordinal: index + 1,
      count: 1,
      excerpt: documentId,
    })),
    occurrences_truncated: false,
  }
}

function containsEdge(documentId: string): KnowledgeGraphEdge {
  return {
    id: `edge:contains:${documentId}`,
    source: 'course:course-1',
    target: `document:${documentId}`,
    kind: 'contains',
    weight: 1,
  }
}

function mentionsEdge(documentId: string, conceptId: string, weight: number): KnowledgeGraphEdge {
  return {
    id: `edge:mentions:${documentId}:${conceptId}`,
    source: `document:${documentId}`,
    target: `concept:${conceptId}`,
    kind: 'mentions',
    weight,
  }
}

function coOccursEdge(left: string, right: string, weight: number): KnowledgeGraphEdge {
  return {
    id: `edge:co-occurs:${left}:${right}`,
    source: `concept:${left}`,
    target: `concept:${right}`,
    kind: 'co_occurs',
    weight,
  }
}

function graphWith(nodes: KnowledgeGraphNode[], edges: KnowledgeGraphEdge[]): KnowledgeGraphResponse {
  return {
    course_id: 'course-1',
    tokenizer_version: 'jieba-test:abc123',
    active_document_count: 2,
    included_document_count: 2,
    source_chunk_count: 5,
    node_limit: 64,
    edge_limit: 160,
    truncated: false,
    nodes,
    edges,
  }
}

// Mirrors the projection's edge order: contains, then one primary mention per concept,
// then weaker mentions, then co-occurrences.
function multiDocumentGraph(): KnowledgeGraphResponse {
  return graphWith(
    [
      courseNode(),
      documentNode('doc-a', '01-process.pdf'),
      documentNode('doc-b', '02-sync.pdf'),
      conceptNode('process', 9, ['doc-a']),
      conceptNode('thread', 6, ['doc-a']),
      conceptNode('scheduling', 4, ['doc-b']),
      conceptNode('semaphore', 2, ['doc-b']),
      conceptNode('orphan', 2),
    ],
    [
      containsEdge('doc-a'),
      containsEdge('doc-b'),
      mentionsEdge('doc-a', 'process', 9),
      mentionsEdge('doc-a', 'thread', 6),
      mentionsEdge('doc-b', 'scheduling', 4),
      mentionsEdge('doc-b', 'semaphore', 2),
      mentionsEdge('doc-b', 'process', 1),
      mentionsEdge('doc-a', 'scheduling', 1),
      coOccursEdge('process', 'thread', 4),
      coOccursEdge('process', 'scheduling', 2),
    ],
  )
}

function overlaps(left: LayoutCluster, right: LayoutCluster): boolean {
  return (
    left.x < right.x + right.width &&
    right.x < left.x + left.width &&
    left.y < right.y + right.height &&
    right.y < left.y + left.height
  )
}

describe('primaryDocumentByConcept', () => {
  it('reads the primary document from the first mention edge', () => {
    const primary = primaryDocumentByConcept(multiDocumentGraph())

    expect(primary.get('concept:process')).toBe('document:doc-a')
    expect(primary.get('concept:scheduling')).toBe('document:doc-b')
    expect(primary.get('concept:thread')).toBe('document:doc-a')
  })

  it('falls back to the first occurrence when a concept has no mention edge', () => {
    const graph = graphWith(
      [courseNode(), documentNode('doc-c', '03-cache.pdf'), conceptNode('cache', 3, ['doc-c'])],
      [containsEdge('doc-c')],
    )

    expect(primaryDocumentByConcept(graph).get('concept:cache')).toBe('document:doc-c')
  })

  it('leaves a concept without any document signal unassigned', () => {
    const graph = graphWith([courseNode(), conceptNode('orphan', 2)], [])

    expect(primaryDocumentByConcept(graph).has('concept:orphan')).toBe(false)
  })
})

describe('conceptSizeTier', () => {
  it('assigns tiers by global rank so a concept keeps one tier across clusters', () => {
    expect(conceptSizeTier(0, 4)).toBe('major')
    expect(conceptSizeTier(1, 4)).toBe('standard')
    expect(conceptSizeTier(2, 4)).toBe('standard')
    expect(conceptSizeTier(3, 4)).toBe('minor')
  })

  it('treats a single concept as major and an empty graph as standard', () => {
    expect(conceptSizeTier(0, 1)).toBe('major')
    expect(conceptSizeTier(0, 0)).toBe('standard')
  })
})

describe('buildGraphLayout', () => {
  it('groups concepts under the cluster of their primary document', () => {
    const layout = buildGraphLayout(multiDocumentGraph())
    const clusters = new Map(layout.clusters.map((cluster) => [cluster.documentNodeId, cluster]))

    expect(clusters.get('document:doc-a')?.conceptNodeIds).toEqual(['concept:process', 'concept:thread'])
    expect(clusters.get('document:doc-b')?.conceptNodeIds).toEqual(['concept:scheduling', 'concept:semaphore'])
    expect(clusters.get('document:doc-a')?.label).toBe('01-process.pdf')
  })

  it('places the unassigned cluster last', () => {
    const layout = buildGraphLayout(multiDocumentGraph())
    const last = layout.clusters[layout.clusters.length - 1]

    expect(last?.documentNodeId).toBeNull()
    expect(last?.label).toBe(UNASSIGNED_CLUSTER_LABEL)
    expect(last?.conceptNodeIds).toEqual(['concept:orphan'])
  })

  it('positions every concept exactly once', () => {
    const layout = buildGraphLayout(multiDocumentGraph())
    const conceptIds = layout.nodes.map((node) => node.id).filter((id) => id.startsWith('concept:'))

    expect(conceptIds).toHaveLength(layout.clusters.reduce((sum, cluster) => sum + cluster.conceptNodeIds.length, 0))
    expect(new Set(conceptIds).size).toBe(conceptIds.length)
    expect(new Set(conceptIds)).toEqual(
      new Set(['concept:process', 'concept:thread', 'concept:scheduling', 'concept:semaphore', 'concept:orphan']),
    )
  })

  it('places each document node at its own cluster header slot', () => {
    const layout = buildGraphLayout(multiDocumentGraph())
    for (const cluster of layout.clusters) {
      if (!cluster.documentNodeId) continue
      const document = layout.nodes.find((node) => node.id === cluster.documentNodeId)
      expect(document).toBeDefined()
      expect(document!.x).toBe(cluster.headerX)
      expect(document!.y).toBe(cluster.headerY)
    }
  })

  it('gives a position to documents that own no selected concept', () => {
    const graph = graphWith(
      [
        courseNode(),
        documentNode('doc-a', '01-process.pdf'),
        documentNode('doc-empty', '09-appendix.pdf'),
        conceptNode('process', 4, ['doc-a']),
      ],
      [containsEdge('doc-a'), containsEdge('doc-empty'), mentionsEdge('doc-a', 'process', 4)],
    )
    const layout = buildGraphLayout(graph)

    const emptyDocument = layout.nodes.find((node) => node.id === 'document:doc-empty')
    expect(emptyDocument).toBeDefined()
    expect(layout.clusters.map((cluster) => cluster.documentNodeId)).toEqual(['document:doc-a', 'document:doc-empty'])
  })

  it('packs a cluster into a balanced block instead of a single wide shelf', () => {
    const buildCluster = (conceptCount: number): LayoutCluster => {
      const concepts = Array.from({ length: conceptCount }, (_, index) =>
        conceptNode(`c${index}`, conceptCount - index, ['doc-a']),
      )
      const graph = graphWith(
        [courseNode(), documentNode('doc-a', '01-process.pdf'), ...concepts],
        [
          containsEdge('doc-a'),
          ...Array.from({ length: conceptCount }, (_, index) =>
            mentionsEdge('doc-a', `c${index}`, conceptCount - index),
          ),
        ],
      )
      return buildGraphLayout(graph).clusters[0]!
    }

    // 3 concepts become 2 columns x 2 rows; 6 become 3 columns x 2 rows.
    const three = buildCluster(3)
    expect(three.width).toBe(CLUSTER_PADDING * 2 + 2 * CARD_WIDTH + CLUSTER_COLUMN_GAP)
    expect(three.height).toBe(CLUSTER_PADDING * 2 + CARD_HEIGHT + 2 * CARD_HEIGHT + CLUSTER_ROW_GAP)

    const six = buildCluster(6)
    expect(six.width).toBe(CLUSTER_PADDING * 2 + 3 * CARD_WIDTH + 2 * CLUSTER_COLUMN_GAP)
    expect(six.height).toBe(three.height)
  })

  it('never overlaps two clusters', () => {
    const layout = buildGraphLayout(multiDocumentGraph())

    for (let left = 0; left < layout.clusters.length; left += 1) {
      for (let right = left + 1; right < layout.clusters.length; right += 1) {
        expect(overlaps(layout.clusters[left]!, layout.clusters[right]!)).toBe(false)
      }
    }
  })

  it('centers the course node above the whole cluster grid', () => {
    const layout = buildGraphLayout(multiDocumentGraph())
    const course = layout.nodes.find((node) => node.id === 'course:course-1')

    expect(course).toBeDefined()
    const minX = Math.min(...layout.clusters.map((cluster) => cluster.x))
    const maxX = Math.max(...layout.clusters.map((cluster) => cluster.x + cluster.width))
    expect(course!.x + COURSE_WIDTH / 2).toBeCloseTo((minX + maxX) / 2, 5)
    expect(course!.y).toBe(0)
    for (const cluster of layout.clusters) {
      expect(cluster.y).toBeGreaterThanOrEqual(COURSE_HEIGHT)
    }
  })

  it('is deterministic and does not mutate its input', () => {
    const first = multiDocumentGraph()
    const second = multiDocumentGraph()
    const snapshot = JSON.stringify(first)

    expect(buildGraphLayout(first)).toEqual(buildGraphLayout(second))
    expect(JSON.stringify(first)).toBe(snapshot)
  })

  it('returns an empty layout for a graph without concepts', () => {
    const layout = buildGraphLayout(graphWith([courseNode()], []))

    expect(layout.clusters).toEqual([])
    expect(layout.nodes).toEqual([{ id: 'course:course-1', x: 0, y: 0, sizeTier: 'standard' }])
  })

  it('keeps a 12-document, 69-concept graph clear of every cluster header', () => {
    const documentCount = 12
    const conceptCount = 69
    const documents = Array.from({ length: documentCount }, (_, index) => {
      const ordinal = String(index + 1).padStart(2, '0')
      return { id: `doc-${ordinal}`, label: `资料${ordinal}.md` }
    })
    const concepts = Array.from({ length: conceptCount }, (_, index) => {
      const document = documents[index % documentCount]!
      return { id: `p${index + 1}`, documentId: document.id, frequency: 200 - index }
    })
    const graph = graphWith(
      [
        courseNode(),
        ...documents.map((document) => documentNode(document.id, document.label)),
        ...concepts.map((concept) =>
          conceptNode(concept.id, concept.frequency, [concept.documentId]),
        ),
      ],
      [
        ...documents.map((document) => containsEdge(document.id)),
        ...concepts.map((concept) =>
          mentionsEdge(concept.documentId, concept.id, concept.frequency),
        ),
      ],
    )
    const layout = buildGraphLayout(graph)
    for (const cluster of layout.clusters) {
      const header = {
        left: cluster.headerX,
        right: cluster.headerX + cluster.width - CLUSTER_PADDING * 2,
        top: cluster.headerY,
        bottom: cluster.headerY + CARD_HEIGHT,
      }
      for (const node of layout.nodes.filter((candidate) => candidate.id.startsWith('concept:'))) {
        const conceptRect = {
          left: node.x,
          right: node.x + CARD_WIDTH,
          top: node.y,
          bottom: node.y + CARD_HEIGHT,
        }
        const overlapsHeader =
          conceptRect.left < header.right &&
          header.left < conceptRect.right &&
          conceptRect.top < header.bottom &&
          header.top < conceptRect.bottom
        expect(
          overlapsHeader,
          `${node.id} overlaps ${cluster.label} header`,
        ).toBe(false)
      }
    }
  })
})
