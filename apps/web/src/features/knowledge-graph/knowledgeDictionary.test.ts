import { describe, expect, it } from 'vitest'

import type { LearningUnit } from '../../api/types'
import type { KnowledgeGraphEdge, KnowledgeGraphNode, KnowledgeGraphOccurrence } from './knowledgeGraphApi'
import {
  buildDictionaryEntry,
  conceptContext,
  conceptQuestion,
  dictionaryEvidences,
  graphSearchRank,
  graphSourceKey,
  groupDictionaryRelationships,
  learningUnitsForConcept,
  relationshipEvidence,
  uniqueEvidence,
} from './knowledgeDictionary'

function occurrence(overrides: Partial<KnowledgeGraphOccurrence> = {}): KnowledgeGraphOccurrence {
  return {
    document_id: 'document-1',
    document_name: '01-process.pdf',
    revision_id: 'revision-1',
    chunk_id: 'chunk-1',
    locator_kind: 'page',
    page_ordinal: 1,
    section_path: ['进程管理'],
    chunk_ordinal: 1,
    count: 2,
    excerpt: '进程是资源分配和调度的基本单位。',
    ...overrides,
  }
}

function concept(overrides: Partial<KnowledgeGraphNode> = {}): KnowledgeGraphNode {
  return {
    id: 'concept:process',
    kind: 'concept',
    label: '进程',
    document_id: null,
    revision_id: null,
    page_count: null,
    frequency: 4,
    document_count: 1,
    occurrence_count: 2,
    occurrences: [occurrence()],
    occurrences_truncated: false,
    ...overrides,
  }
}

function documentNode(): KnowledgeGraphNode {
  return {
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
  }
}

function learningUnit(overrides: Partial<LearningUnit> = {}): LearningUnit {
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
        chunk_id: 'chunk-1',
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

describe('knowledgeDictionary', () => {
  it('keys and deduplicates evidence by document, revision, and chunk', () => {
    const first = occurrence()
    const sameSource = occurrence({ count: 1, section_path: ['另一段'] })
    const newRevision = occurrence({ revision_id: 'revision-2' })
    const node = concept({ occurrences: [first, sameSource, newRevision] })

    expect(graphSourceKey(first)).toBe('document-1\u001frevision-1\u001fchunk-1')
    expect(dictionaryEvidences(node).map((evidence) => evidence.key)).toEqual([
      'document-1\u001frevision-1\u001fchunk-1',
      'document-1\u001frevision-2\u001fchunk-1',
    ])
  })

  it('builds an honest Stage 1 entry without generated fields', () => {
    const entry = buildDictionaryEntry({
      concept: concept(),
      primaryDocumentLabel: '01-process.pdf',
      relationships: [],
      learningUnits: [learningUnit()],
    })

    expect(entry.enrichment).toBeNull()
    expect(entry.primaryDocumentLabel).toBe('01-process.pdf')
    expect(entry.sourceExcerpt?.occurrence.excerpt).toContain('资源分配')
    expect(entry.evidences).toHaveLength(1)
    expect(entry.learningUnits[0]?.label).toBe('进程')
    expect(entry).not.toHaveProperty('definition')
    expect(entry).not.toHaveProperty('constraints')
  })

  it('handles concepts without occurrences without inventing evidence', () => {
    const entry = buildDictionaryEntry({
      concept: concept({ occurrences: [], occurrence_count: 0, frequency: 1 }),
      relationships: [],
      learningUnits: [],
    })

    expect(entry.evidences).toEqual([])
    expect(entry.sourceExcerpt).toBeUndefined()
  })

  it('groups only the real statistical relationship kinds', () => {
    const nodesById = new Map([
      ['document:document-1', documentNode()],
      ['concept:process', concept()],
      ['concept:scheduling', concept({ id: 'concept:scheduling', label: '调度', occurrences: [] })],
    ])
    const edges: KnowledgeGraphEdge[] = [
      { id: 'contains', source: 'course:one', target: 'document:document-1', kind: 'contains', weight: 1 },
      { id: 'mentions', source: 'document:document-1', target: 'concept:process', kind: 'mentions', weight: 4 },
      {
        id: 'co-occurs',
        source: 'concept:process',
        target: 'concept:scheduling',
        kind: 'co_occurs',
        weight: 2,
      },
    ]
    const relationships = edges.map((edge) => ({
      edge,
      description: edge.kind,
      evidence: [],
      neighbor: nodesById.get(edge.kind === 'mentions' ? 'document:document-1' : 'concept:scheduling')!,
    }))

    const groups = groupDictionaryRelationships(relationships)

    expect(groups.contains.map((item) => item.edge.id)).toEqual(['contains'])
    expect(groups.mentions.map((item) => item.edge.id)).toEqual(['mentions'])
    expect(groups.co_occurs.map((item) => item.edge.id)).toEqual(['co-occurs'])
  })

  it('matches exact concept learning units before broader label matches', () => {
    const node = concept()
    const units = [
      learningUnit({ id: 'broad', label: '进程管理', sources: [] }),
      learningUnit({ id: 'exact', label: '进程' }),
      learningUnit({ id: 'section', label: '进程', kind: 'section' }),
    ]

    expect(learningUnitsForConcept(node, units).map((unit) => unit.id)).toEqual(['exact', 'broad'])
  })

  it('reuses source ordering for query context and caps it at four unique chunks', () => {
    const node = concept({
      occurrences: [
        occurrence({ chunk_id: 'one', count: 1, page_ordinal: 1, chunk_ordinal: 1 }),
        occurrence({ chunk_id: 'two', count: 3, page_ordinal: 2, chunk_ordinal: 1 }),
        occurrence({ chunk_id: 'two', count: 2, page_ordinal: 3, chunk_ordinal: 1 }),
        occurrence({ chunk_id: 'three', count: 2, page_ordinal: 2, chunk_ordinal: 2 }),
        occurrence({ chunk_id: 'four', count: 1, page_ordinal: 3, chunk_ordinal: 2 }),
        occurrence({ chunk_id: 'five', count: 1, page_ordinal: 4, chunk_ordinal: 1 }),
      ],
    })

    expect(conceptContext(node)?.anchors.map((anchor) => anchor.chunk_id)).toEqual(['two', 'three', 'one', 'four'])
    expect(conceptQuestion('  进程  ')).toBe('根据当前课程资料，概括“进程”在课程内容中的含义，并说明它与直接关联概念的联系。')
  })

  it('keeps relationship evidence deterministic and bounded', () => {
    const document = documentNode()
    const process = concept({
      occurrences: [
        occurrence({ excerpt: '第三条', page_ordinal: 3 }),
        occurrence({ excerpt: '第一条', page_ordinal: 1, chunk_id: 'chunk-1' }),
        occurrence({ excerpt: '第二条', page_ordinal: 2, chunk_id: 'chunk-2' }),
      ],
    })
    const nodesById = new Map([
      [document.id, document],
      [process.id, process],
    ])

    expect(
      relationshipEvidence(
        { id: 'mentions', source: document.id, target: process.id, kind: 'mentions', weight: 3 },
        nodesById,
      ),
    ).toEqual(['第一条', '第二条'])
    expect(uniqueEvidence(['同一句', '同一句', '第二句', '第三句'])).toEqual(['同一句', '第二句'])
  })
})

it('matches search-only aliases and keeps both scheduling senses discoverable', () => {
  const issue = concept({ label: '指令发射与完成调度', search_aliases: ['调度', '多流水线调度'] })
  const launch = concept({ label: '非线性流水线任务启动调度', search_aliases: ['调度'] })
  expect(graphSearchRank(issue, '多流水线调度')).toBe(0)
  expect([issue, launch].map((node) => graphSearchRank(node, '调度'))).toEqual([0, 0])
  expect(graphSearchRank(concept({ label: '互连网络', search_aliases: ['互联网络'] }), '互联网络')).toBe(0)
  expect(graphSearchRank(concept(), '调度')).toBe(2)
})
