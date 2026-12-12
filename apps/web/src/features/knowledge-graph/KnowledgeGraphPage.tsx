import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { FileSearch, LoaderCircle } from 'lucide-react'
import { useState } from 'react'

import { useWorkspace } from '../../app/WorkspaceContext'
import { ErrorNotice } from '../../components/ui/ErrorNotice'
import { PageHeader } from '../../components/ui/PageHeader'
import { KnowledgeGraphViewer } from './KnowledgeGraphWorkspace'
import { knowledgeGraphApi } from './knowledgeGraphApi'

// eslint-disable-next-line react-refresh/only-export-components
export { describeGraphRelationship, KnowledgeGraphViewer } from './KnowledgeGraphWorkspace'

export function KnowledgeGraphPage() {
  const { courseId } = useWorkspace()
  const [expanded, setExpanded] = useState(true)
  const coreQuery = useQuery({
    queryKey: ['knowledge-graph', courseId, 'core'],
    queryFn: ({ signal }) => knowledgeGraphApi.getCourseKnowledgeGraph(courseId, { expanded: false, signal }),
    retry: false,
  })
  const expandedQuery = useQuery({
    queryKey: ['knowledge-graph', courseId, 'expanded'],
    queryFn: ({ signal }) => knowledgeGraphApi.getCourseKnowledgeGraph(courseId, { expanded: true, signal }),
    enabled: expanded && coreQuery.isSuccess,
    placeholderData: keepPreviousData,
    retry: false,
  })
  const graph = expanded ? (expandedQuery.data ?? coreQuery.data) : coreQuery.data
  const conceptCount = graph?.nodes.filter((node) => node.kind === 'concept').length ?? 0
  const loading = graph === undefined && (coreQuery.isLoading || (expanded && expandedQuery.isLoading))
  const fatalError = graph === undefined && (coreQuery.error ?? expandedQuery.error)
  const expansionError = graph !== undefined && expanded ? expandedQuery.error : null

  return (
    <div className="page page--knowledge-graph">
      <PageHeader
        kicker="概念脉络"
        meta={graph ? `${graph.included_document_count} 份资料 · ${conceptCount} 个高频概念` : '当前课程资料'}
        title="课程概念地图"
      />
      {loading ? (
        <section className="knowledge-graph-state loading-state" aria-live="polite">
          <LoaderCircle aria-hidden="true" className="spin" size={20} />
          <span>加载概念地图</span>
        </section>
      ) : fatalError ? (
        <ErrorNotice
          error={fatalError}
          onRetry={() => {
            void coreQuery.refetch()
            if (expanded) void expandedQuery.refetch()
          }}
          title="概念地图不可用"
        />
      ) : graph && conceptCount === 0 ? (
        <section className="knowledge-graph-state">
          <FileSearch aria-hidden="true" size={25} />
          <h3>暂无高频概念</h3>
          <p>{graph.active_document_count === 0 ? '当前课程没有已就绪资料。' : '当前资料中的概念频次不足。'}</p>
        </section>
      ) : graph ? (
        <KnowledgeGraphViewer
          expansion={{
            expanded,
            loading: expandedQuery.isFetching,
            error: expansionError,
            onRetry: () => void expandedQuery.refetch(),
            onToggle: () => setExpanded((current) => !current),
          }}
          graph={graph}
          key={`${graph.course_id}:${graph.source_chunk_count}`}
        />
      ) : null}
    </div>
  )
}
