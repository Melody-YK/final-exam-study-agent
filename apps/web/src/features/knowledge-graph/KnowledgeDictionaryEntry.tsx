import { Eye, GraduationCap, LoaderCircle, MessageSquarePlus } from 'lucide-react'

import type {
  KnowledgeDictionaryClaim,
  KnowledgeDictionaryEntry as KnowledgeDictionaryEnrichment,
  KnowledgeDictionaryEvidence,
} from '../../api/types'
import { formatSourceLocator } from '../source-viewer/sourceLocator'
import {
  canStartLearning,
  learningPracticeLabels,
  masteryLabels,
  type DictionaryEntryModel,
  type DictionaryEvidence,
  type DictionaryRelationship,
} from './knowledgeDictionary'
import type { KnowledgeGraphOccurrence } from './knowledgeGraphApi'

const relationshipLabels = {
  contains: '课程包含',
  mentions: '资料提及',
  co_occurs: '共同出现',
} as const

export function KnowledgeDictionaryEntry({
  entry,
  readOnly = false,
  selectedEvidenceKey,
  onSelectEvidence,
  onOpenOccurrence,
  onAskConcept,
  onStartLearning,
  onSelectRelationship,
  previewLoadingChunkId,
  enrichment,
  conceptLabels,
  onOpenDictionaryEvidence,
}: {
  entry: DictionaryEntryModel
  readOnly?: boolean
  selectedEvidenceKey?: string
  onSelectEvidence: (key: string) => void
  onOpenOccurrence?: (occurrence: KnowledgeGraphOccurrence) => void
  onAskConcept?: () => void
  onStartLearning?: () => void
  onSelectRelationship: (relationship: DictionaryRelationship) => void
  previewLoadingChunkId?: string
  enrichment?: KnowledgeDictionaryEnrichment
  conceptLabels?: ReadonlyMap<string, string>
  onOpenDictionaryEvidence?: (evidence: KnowledgeDictionaryEvidence) => void
}) {
  const { concept, sourceExcerpt } = entry
  const claims = enrichment?.claims ?? []
  const claimsByKind = (kind: KnowledgeDictionaryClaim['kind']) =>
    claims.filter((claim) => claim.kind === kind)
  const definition = claimsByKind('definition')[0]
  const scope = claimsByKind('scope')[0]
  const aliases = claimsByKind('alias')
  const prerequisites = claimsByKind('prerequisite')
  const questions = claimsByKind('common_question')
  const constraints = claimsByKind('constraint')
  const semanticRelations = claimsByKind('relation')

  return (
    <article className="knowledge-dictionary-entry" aria-labelledby="knowledge-dictionary-title">
      <header className="knowledge-dictionary-entry__head">
        <div>
          <span className="knowledge-dictionary-entry__kind">Term · 概念</span>
          {enrichment ? (
            <span className="knowledge-dictionary-entry__version">词典 v{enrichment.version}</span>
          ) : null}
          <h2 id="knowledge-dictionary-title" tabIndex={-1}>
            {concept.label}
          </h2>
          <div className="knowledge-dictionary-entry__id">{concept.id}</div>
          {aliases.length > 0 ? (
            <div className="knowledge-dictionary-entry__aliases" aria-label="概念别名">
              {aliases.map((claim) => (
                <span key={claim.id}>{claim.text}</span>
              ))}
            </div>
          ) : null}
          {enrichment?.stale ? (
            <p className="knowledge-dictionary-entry__stale" role="status">
              词典来源已变化，当前内容保留用于回看，需要重新补全后才能视为最新。
            </p>
          ) : null}
        </div>
        {!readOnly ? (
          <div className="knowledge-dictionary-entry__actions">
            {onAskConcept ? (
              <button className="button button--primary button--small" onClick={onAskConcept} type="button">
                <MessageSquarePlus aria-hidden="true" size={14} />
                问这个概念
              </button>
            ) : null}
            {onStartLearning ? (
              <button className="button button--small" onClick={onStartLearning} type="button">
                <GraduationCap aria-hidden="true" size={14} />
                开始练习
              </button>
            ) : null}
          </div>
        ) : null}
      </header>

      <dl className="knowledge-dictionary-entry__summary" aria-label="概念摘要">
        <div>
          <dt>出现次数</dt>
          <dd>{concept.frequency ?? 0}</dd>
        </div>
        <div>
          <dt>资料数</dt>
          <dd>{concept.document_count ?? 0}</dd>
        </div>
        <div>
          <dt>证据片段</dt>
          <dd>{entry.evidences.length}</dd>
        </div>
        <div>
          <dt>主资料</dt>
          <dd>{entry.primaryDocumentLabel ?? '未归属'}</dd>
        </div>
      </dl>

      <section className="knowledge-dictionary-section" aria-labelledby="dictionary-excerpt-title">
        <div className="knowledge-dictionary-section__head">
          <h3 id="dictionary-excerpt-title">课件摘录</h3>
          <span>Definition source excerpt</span>
        </div>
        {definition ? (
          <div className="knowledge-dictionary-excerpt">
            <p>{definition.text}</p>
            <ClaimEvidence evidence={definition.evidence} onOpenEvidence={onOpenDictionaryEvidence} />
          </div>
        ) : sourceExcerpt ? (
          <div className="knowledge-dictionary-excerpt">
            <p>{sourceExcerpt.occurrence.excerpt}</p>
            <button
              className="knowledge-dictionary-evidence-link"
              onClick={() => {
                onSelectEvidence(sourceExcerpt.key)
                onOpenOccurrence?.(sourceExcerpt.occurrence)
              }}
              type="button"
            >
              {sourceExcerpt.occurrence.document_name} ·{' '}
              {formatSourceLocator(
                {
                  kind: sourceExcerpt.occurrence.locator_kind,
                  ordinal: sourceExcerpt.occurrence.page_ordinal,
                },
                sourceExcerpt.occurrence.section_path,
              )}
            </button>
          </div>
        ) : (
          <p className="knowledge-dictionary-empty">当前概念还没有可定位的课件摘录。</p>
        )}
        <p className="knowledge-dictionary-stage-note">
          {enrichment
            ? `结构化内容来自词典 v${enrichment.version}，每条已发布结论均绑定课件证据。`
            : '当前展示真实课件摘录。结构化定义、适用范围和使用约束需要在词典补全阶段生成并逐条校验。'}
        </p>
      </section>

      {scope ? (
        <section className="knowledge-dictionary-section" aria-labelledby="dictionary-scope-title">
          <div className="knowledge-dictionary-section__head">
            <h3 id="dictionary-scope-title">适用范围</h3>
            <span>Scope</span>
          </div>
          <div className="knowledge-dictionary-excerpt">
            <p>{scope.text}</p>
            <ClaimEvidence evidence={scope.evidence} onOpenEvidence={onOpenDictionaryEvidence} />
          </div>
        </section>
      ) : null}

      {prerequisites.length > 0 || questions.length > 0 ? (
        <section className="knowledge-dictionary-section" aria-labelledby="dictionary-learning-title">
          <div className="knowledge-dictionary-section__head">
            <h3 id="dictionary-learning-title">学习前置与常见问法</h3>
            <span>Prerequisite / Question</span>
          </div>
          <ul className="knowledge-dictionary-claim-list">
            {[...prerequisites, ...questions].map((claim) => (
              <li key={claim.id}>
                <span>{claim.kind === 'prerequisite' ? '前置' : '问法'}</span>
                <p>{claim.text}</p>
                <ClaimEvidence evidence={claim.evidence} onOpenEvidence={onOpenDictionaryEvidence} />
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <section className="knowledge-dictionary-section" aria-labelledby="dictionary-mapping-title">
        <div className="knowledge-dictionary-section__head">
          <h3 id="dictionary-mapping-title">学习映射</h3>
          <span>Mapping</span>
        </div>
        <div className="knowledge-dictionary-mapping">
          <div>
            <span>课件</span>
            <strong>{entry.primaryDocumentLabel ?? '尚未归属主资料'}</strong>
            <small>{entry.evidences.length} 个可定位证据片段</small>
          </div>
          <div>
            <span>笔记 / 练习</span>
            {entry.learningUnits.length > 0 ? (
              <ul>
                {entry.learningUnits.map((unit) => (
                  <li key={unit.id}>
                    <strong>{unit.label}</strong>
                    <small>
                      {masteryLabels[unit.mastery_level]} ·{' '}
                      {unit.practice_status ? learningPracticeLabels[unit.practice_status] : '可查看'}
                    </small>
                    {!readOnly && onStartLearning && canStartLearning(unit) ? (
                      <button className="button button--small" onClick={onStartLearning} type="button">
                        开始练习
                      </button>
                    ) : null}
                  </li>
                ))}
              </ul>
            ) : (
              <small>尚未匹配到概念级学习单元。</small>
            )}
          </div>
          <div>
            <span>问答</span>
            <strong>围绕当前证据继续追问</strong>
            <small>发送时保留最多四个去重来源锚点。</small>
          </div>
        </div>
      </section>

      <section className="knowledge-dictionary-section" aria-labelledby="dictionary-constraint-title">
        <div className="knowledge-dictionary-section__head">
          <h3 id="dictionary-constraint-title">使用约束</h3>
          <span>Constraint</span>
        </div>
        {constraints.length > 0 ? (
          <ul className="knowledge-dictionary-claim-list">
            {constraints.map((claim) => (
              <li key={claim.id}>
                <span>{claim.constraint_kind ?? '约束'}</span>
                <p>{claim.text}</p>
                <ClaimEvidence evidence={claim.evidence} onOpenEvidence={onOpenDictionaryEvidence} />
              </li>
            ))}
          </ul>
        ) : (
          <p className="knowledge-dictionary-empty">
            尚未补全。这里不会用通用套话代替课程约束，补全内容必须逐条关联课件证据。
          </p>
        )}
      </section>

      <section className="knowledge-dictionary-section" aria-labelledby="dictionary-relations-title">
        <div className="knowledge-dictionary-section__head">
          <h3 id="dictionary-relations-title">直接关系</h3>
          <span>Relation · {entry.relationships.length}</span>
        </div>
        {entry.relationships.length > 0 ? (
          <ul className="knowledge-dictionary-relations" aria-label="词典直接关系">
            {entry.relationships.map((relationship) => (
              <li key={relationship.edge.id}>
                <span>{relationshipLabels[relationship.edge.kind]}</span>
                <button onClick={() => onSelectRelationship(relationship)} type="button">
                  {relationship.neighbor.label}
                </button>
                <small>{relationship.description}</small>
              </li>
            ))}
          </ul>
        ) : (
          <p className="knowledge-dictionary-empty">当前概念没有可显示的统计关系。</p>
        )}
      </section>

      {semanticRelations.length > 0 ? (
        <section className="knowledge-dictionary-section" aria-labelledby="dictionary-semantic-title">
          <div className="knowledge-dictionary-section__head">
            <h3 id="dictionary-semantic-title">词典语义关系</h3>
            <span>Validated Relation · {semanticRelations.length}</span>
          </div>
          <ul className="knowledge-dictionary-claim-list">
            {semanticRelations.map((claim) => (
              <li key={claim.id}>
                <span>{claim.relation_type ?? '相关'}</span>
                <strong>
                  {claim.target_concept_key
                    ? (conceptLabels?.get(claim.target_concept_key) ?? claim.target_concept_key)
                    : '未命名目标'}
                </strong>
                <p>{claim.text}</p>
                <ClaimEvidence evidence={claim.evidence} onOpenEvidence={onOpenDictionaryEvidence} />
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <section className="knowledge-dictionary-section" aria-labelledby="dictionary-evidence-title">
        <div className="knowledge-dictionary-section__head">
          <h3 id="dictionary-evidence-title">课件证据</h3>
          <span>Evidence · {entry.evidences.length}</span>
        </div>
        {entry.evidences.length > 0 ? (
          <ol className="knowledge-dictionary-evidence-list">
            {entry.evidences.map((evidence: DictionaryEvidence) => (
              <li className={selectedEvidenceKey === evidence.key ? 'is-selected' : undefined} key={evidence.key}>
                <div>
                  <strong>{evidence.occurrence.document_name}</strong>
                  <span>
                    {formatSourceLocator(
                      { kind: evidence.occurrence.locator_kind, ordinal: evidence.occurrence.page_ordinal },
                      evidence.occurrence.section_path,
                    )}{' '}
                    · 第 {evidence.occurrence.chunk_ordinal} 个内容片段
                  </span>
                </div>
                <p>{evidence.occurrence.excerpt}</p>
                <div className="knowledge-dictionary-evidence-list__actions">
                  <button
                    aria-pressed={selectedEvidenceKey === evidence.key}
                    className="button button--small"
                    onClick={() => onSelectEvidence(evidence.key)}
                    type="button"
                  >
                    {selectedEvidenceKey === evidence.key ? '当前证据' : '选择此证据'}
                  </button>
                  {!readOnly && onOpenOccurrence ? (
                    <button
                      className="button button--small"
                      disabled={previewLoadingChunkId !== undefined}
                      onClick={() => {
                        onSelectEvidence(evidence.key)
                        onOpenOccurrence(evidence.occurrence)
                      }}
                      type="button"
                    >
                      {previewLoadingChunkId === evidence.occurrence.chunk_id ? (
                        <LoaderCircle aria-hidden="true" className="spin" size={14} />
                      ) : (
                        <Eye aria-hidden="true" size={14} />
                      )}
                      查看原文
                    </button>
                  ) : null}
                </div>
              </li>
            ))}
          </ol>
        ) : (
          <p className="knowledge-dictionary-empty">当前概念还没有可定位的证据。</p>
        )}
      </section>
    </article>
  )
}

function ClaimEvidence({
  evidence,
  onOpenEvidence,
}: {
  evidence: KnowledgeDictionaryEvidence[]
  onOpenEvidence?: (evidence: KnowledgeDictionaryEvidence) => void
}) {
  if (evidence.length === 0) return null
  return (
    <div className="knowledge-dictionary-claim-evidence" aria-label="结论证据">
      {evidence.map((item) => (
        <button
          key={item.id}
          onClick={() => onOpenEvidence?.(item)}
          disabled={!onOpenEvidence}
          type="button"
        >
          {item.document_name} ·{' '}
          {formatSourceLocator(
            { kind: item.locator_kind, ordinal: item.page_ordinal },
            item.section_path,
          )}
        </button>
      ))}
    </div>
  )
}
