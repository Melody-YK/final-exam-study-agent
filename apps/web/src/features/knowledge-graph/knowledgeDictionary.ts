import type { LearningUnit, QueryConceptContext } from '../../api/types'
import type {
  KnowledgeGraphEdge,
  KnowledgeGraphEdgeKind,
  KnowledgeGraphNode,
  KnowledgeGraphNodeKind,
  KnowledgeGraphOccurrence,
} from './knowledgeGraphApi'

export const nodeKindLabels: Record<KnowledgeGraphNodeKind, string> = {
  course: '课程',
  document: '资料',
  concept: '概念',
}

export const masteryLabels: Record<LearningUnit['mastery_level'], string> = {
  new: '未开始',
  learning: '学习中',
  review: '待复习',
  mastered: '已掌握',
}

export const learningPracticeLabels: Record<NonNullable<LearningUnit['practice_status']>, string> = {
  ready: '可练习',
  low_confidence: '低置信度 · 可尝试',
  insufficient_evidence: '资料不足',
  stale: '来源失效',
}

export function canStartLearning(unit: LearningUnit): boolean {
  return unit.status === 'available' && (unit.practice_status === 'ready' || unit.practice_status === 'low_confidence')
}

export type DictionaryEvidence = {
  key: string
  occurrence: KnowledgeGraphOccurrence
}

export type DictionaryRelationship = {
  description: string
  edge: KnowledgeGraphEdge
  evidence: string[]
  neighbor: KnowledgeGraphNode
}

export type DictionaryRelationshipGroups = Record<KnowledgeGraphEdgeKind, DictionaryRelationship[]>

export type DictionaryEntryModel = {
  concept: KnowledgeGraphNode
  primaryDocumentLabel?: string
  sourceExcerpt?: DictionaryEvidence
  evidences: DictionaryEvidence[]
  relationships: DictionaryRelationship[]
  relationshipGroups: DictionaryRelationshipGroups
  learningUnits: LearningUnit[]
  enrichment: null
}

export function normalizeGraphText(value: string): string {
  return value
    .normalize('NFKC')
    .toLocaleLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, '')
}

export function graphSearchRank(node: KnowledgeGraphNode, normalizedQuery: string): number {
  const names = [node.label, ...(node.search_aliases ?? [])].map(normalizeGraphText)
  if (names.includes(normalizedQuery)) return 0
  return names.some((name) => name.includes(normalizedQuery)) ? 1 : 2
}

export function graphSourceKey(source: { chunk_id: string; document_id: string; revision_id: string }): string {
  return [source.document_id, source.revision_id, source.chunk_id].join('\u001f')
}

export function uniqueEvidence(excerpts: string[]): string[] {
  return [...new Set(excerpts.filter((excerpt) => excerpt.trim()))].slice(0, 2)
}

export function dictionaryEvidences(node: KnowledgeGraphNode): DictionaryEvidence[] {
  const seen = new Set<string>()
  return (node.occurrences ?? []).flatMap((occurrence) => {
    const key = graphSourceKey(occurrence)
    if (seen.has(key)) return []
    seen.add(key)
    return [{ key, occurrence }]
  })
}

export function relationshipEvidence(
  edge: KnowledgeGraphEdge,
  nodesById: ReadonlyMap<string, KnowledgeGraphNode>,
): string[] {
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

export function learningUnitsForConcept(node: KnowledgeGraphNode | undefined, units: LearningUnit[]): LearningUnit[] {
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

export function groupDictionaryRelationships(
  relationships: DictionaryRelationship[],
): DictionaryRelationshipGroups {
  const groups: DictionaryRelationshipGroups = {
    contains: [],
    mentions: [],
    co_occurs: [],
  }
  for (const relationship of relationships) groups[relationship.edge.kind].push(relationship)
  return groups
}

export function buildDictionaryEntry({
  concept,
  primaryDocumentLabel,
  relationships,
  learningUnits,
}: {
  concept: KnowledgeGraphNode
  primaryDocumentLabel?: string
  relationships: DictionaryRelationship[]
  learningUnits: LearningUnit[]
}): DictionaryEntryModel {
  const evidences = dictionaryEvidences(concept)
  return {
    concept,
    primaryDocumentLabel,
    sourceExcerpt: evidences[0],
    evidences,
    relationships,
    relationshipGroups: groupDictionaryRelationships(relationships),
    learningUnits,
    enrichment: null,
  }
}

export function conceptQuestion(label: string): string {
  const prefix = '根据当前课程资料，概括“'
  const suffix = '”在课程内容中的含义，并说明它与直接关联概念的联系。'
  const availableLabelLength = 2000 - prefix.length - suffix.length
  return `${prefix}${label.trim().slice(0, availableLabelLength)}${suffix}`
}

export function conceptContext(node: KnowledgeGraphNode): QueryConceptContext | undefined {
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
