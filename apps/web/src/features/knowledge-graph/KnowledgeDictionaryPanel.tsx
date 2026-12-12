import { Crosshair, Eye, GraduationCap, LoaderCircle, MessageSquarePlus, PanelRightClose } from 'lucide-react'

import type { LearningUnit } from '../../api/types'
import { ErrorNotice } from '../../components/ui/ErrorNotice'
import { formatSourceLocator } from '../source-viewer/sourceLocator'
import {
  canStartLearning,
  dictionaryEvidences,
  learningPracticeLabels,
  masteryLabels,
  nodeKindLabels,
  type DictionaryRelationship,
} from './knowledgeDictionary'
import type { KnowledgeGraphNode, KnowledgeGraphOccurrence } from './knowledgeGraphApi'

export function KnowledgeDictionaryPanel({
  node,
  onCollapse,
  primaryDocumentLabel,
  learningUnits,
  learningUnitsError,
  learningUnitsLoading,
  hasConceptUnits,
  onAskConcept,
  onCenterNode,
  onOpenOccurrence,
  onSelectRelationship,
  onStartLearning,
  previewError,
  previewErrorChunkId,
  previewLoadingChunkId,
  relationships,
  selectedEvidenceKey,
  onSelectEvidence,
  onOpenEntry,
}: {
  node: KnowledgeGraphNode
  onCollapse: () => void
  primaryDocumentLabel?: string
  learningUnits: LearningUnit[]
  learningUnitsError: boolean
  learningUnitsLoading: boolean
  hasConceptUnits?: boolean
  onAskConcept?: () => void
  onCenterNode: () => void
  onOpenOccurrence?: (occurrence: KnowledgeGraphOccurrence) => void
  onSelectRelationship: (relationship: DictionaryRelationship) => void
  onStartLearning?: () => void
  previewError: unknown
  previewErrorChunkId?: string
  previewLoadingChunkId?: string
  relationships: DictionaryRelationship[]
  selectedEvidenceKey?: string
  onSelectEvidence?: (key: string) => void
  onOpenEntry?: () => void
}) {
  return (
    <aside className="knowledge-graph-panel knowledge-graph-details" aria-label="节点详情">
      <header>
        <div className="knowledge-graph-details__heading">
          <span>{nodeKindLabels[node.kind]}</span>
          <h3>{node.label}</h3>
        </div>
        <button
          aria-label="收起节点详情"
          className="knowledge-graph-details__collapse"
          onClick={onCollapse}
          title="收起节点详情"
          type="button"
        >
          <PanelRightClose aria-hidden="true" size={15} />
        </button>
      </header>
      <div className="knowledge-graph-details__actions">
        {node.kind === 'concept' && onAskConcept ? (
          <button className="button button--primary button--small" onClick={onAskConcept} type="button">
            <MessageSquarePlus aria-hidden="true" size={15} />
            围绕此概念提问
          </button>
        ) : null}
        <button className="button button--small knowledge-graph-details__center" onClick={onCenterNode} type="button">
          <Crosshair aria-hidden="true" size={15} />
          居中
        </button>
        {node.kind === 'concept' && onOpenEntry ? (
          <button className="button button--small" onClick={onOpenEntry} type="button">
            打开完整词典条目
          </button>
        ) : null}
      </div>
      <dl className="knowledge-graph-fields" aria-label="节点字段">
        {node.kind === 'course' ? (
          <div>
            <dt>说明</dt>
            <dd>当前课程中已就绪的资料与高频概念。</dd>
          </div>
        ) : null}
        {node.kind === 'document' ? (
          <div>
            <dt>页数</dt>
            <dd>{node.page_count ?? '未知'}</dd>
          </div>
        ) : null}
        {node.kind === 'concept' ? (
          <>
            <div>
              <dt>出现次数</dt>
              <dd>{node.frequency}</dd>
            </div>
            <div>
              <dt>资料数</dt>
              <dd>{node.document_count}</dd>
            </div>
            <div>
              <dt>片段数</dt>
              <dd>{node.occurrence_count}</dd>
            </div>
            <div>
              <dt>主资料</dt>
              <dd>{primaryDocumentLabel ?? '未归属'}</dd>
            </div>
          </>
        ) : null}
      </dl>
      {node.kind === 'concept' ? (
        <section className="knowledge-graph-learning-status">
          <h4>学习状态</h4>
          {learningUnitsLoading ? (
            <p className="knowledge-graph-details__muted">正在读取学习状态。</p>
          ) : learningUnitsError ? (
            <p className="knowledge-graph-details__muted">学习状态暂时不可用。</p>
          ) : learningUnits.length > 0 ? (
            <ul>
              {learningUnits.map((unit) => (
                <li key={unit.id}>
                  <div>
                    <strong>{unit.label}</strong>
                    <span>
                      {masteryLabels[unit.mastery_level]} ·{' '}
                      {unit.practice_status
                        ? learningPracticeLabels[unit.practice_status]
                        : unit.status === 'available'
                          ? '可练习'
                          : '来源失效'}
                    </span>
                  </div>
                  {onStartLearning && canStartLearning(unit) ? (
                    <button
                      aria-label={`开始练习：${unit.label}`}
                      className="button button--small"
                      onClick={onStartLearning}
                      type="button"
                    >
                      <GraduationCap aria-hidden="true" size={14} />
                      开始练习
                    </button>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : (
            <p className="knowledge-graph-details__muted">
              {hasConceptUnits === false
                ? '当前课程还没有概念级学习单元，在「练习」页重新生成后这里会显示掌握度。'
                : '尚未匹配到同名学习单元。'}
            </p>
          )}
        </section>
      ) : null}
      <section className="knowledge-graph-relationships">
        <h4>直接关系</h4>
        {relationships.length > 0 ? (
          <ul aria-label="当前节点关系">
            {relationships.map((relationship) => (
              <li key={relationship.edge.id}>
                <button
                  aria-label={`查看关系证据：${relationship.description}`}
                  className="knowledge-graph-relationship-button"
                  onClick={() => onSelectRelationship(relationship)}
                  type="button"
                >
                  <span className={`knowledge-graph-relationship-kind is-${relationship.edge.kind}`}>
                    {relationship.edge.kind === 'contains'
                      ? '包含'
                      : relationship.edge.kind === 'mentions'
                        ? '提及'
                        : '共同出现'}
                  </span>
                  <span>{relationship.description}</span>
                </button>
                {relationship.evidence.length > 0 ? (
                  <div className="knowledge-graph-relationship-evidence">
                    {relationship.evidence.map((excerpt) => (
                      <p key={excerpt}>{excerpt}</p>
                    ))}
                  </div>
                ) : relationship.edge.kind === 'co_occurs' ? (
                  <small>依据共同内容片段计数，暂未保留可展开的原文片段。</small>
                ) : null}
              </li>
            ))}
          </ul>
        ) : (
          <p className="knowledge-graph-details__muted">当前显示范围内没有直接关系。</p>
        )}
      </section>
      {node.kind === 'concept' ? (
        <div className="knowledge-graph-occurrences">
          <h4>来源位置</h4>
          <ol>
            {dictionaryEvidences(node).map(({ key: evidenceKey, occurrence }) => {
              return (
                <li className={selectedEvidenceKey === evidenceKey ? 'is-selected' : undefined} key={evidenceKey}>
                  <div>
                    <strong>{occurrence.document_name}</strong>
                    <span>
                      {formatSourceLocator(
                        { kind: occurrence.locator_kind, ordinal: occurrence.page_ordinal },
                        occurrence.section_path,
                      )}{' '}
                      · 第 {occurrence.chunk_ordinal} 个内容片段 · 出现 {occurrence.count} 次
                    </span>
                  </div>
                  <p>{occurrence.excerpt}</p>
                  <div className="knowledge-graph-occurrence-actions">
                    {onSelectEvidence ? (
                      <button
                        aria-pressed={selectedEvidenceKey === evidenceKey}
                        className="button button--small"
                        onClick={() => onSelectEvidence(evidenceKey)}
                        type="button"
                      >
                        {selectedEvidenceKey === evidenceKey ? '当前证据' : '选择此证据'}
                      </button>
                    ) : null}
                    {onOpenOccurrence ? (
                      <button
                        className="button button--small knowledge-graph-occurrence-open"
                        disabled={previewLoadingChunkId !== undefined}
                        onClick={() => {
                          onSelectEvidence?.(evidenceKey)
                          onOpenOccurrence(occurrence)
                        }}
                        type="button"
                      >
                        {previewLoadingChunkId === occurrence.chunk_id ? (
                          <LoaderCircle aria-hidden="true" className="spin" size={14} />
                        ) : (
                          <Eye aria-hidden="true" size={14} />
                        )}
                        查看原文
                      </button>
                    ) : null}
                  </div>
                  {onOpenOccurrence && previewError && previewErrorChunkId === occurrence.chunk_id ? (
                    <ErrorNotice error={previewError} title="原文不可用" />
                  ) : null}
                </li>
              )
            })}
          </ol>
          {node.occurrences_truncated ? (
            <p className="knowledge-graph-details__muted">仅显示前 12 个来源位置。</p>
          ) : null}
        </div>
      ) : null}
    </aside>
  )
}
