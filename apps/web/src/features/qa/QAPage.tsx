import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertCircle,
  ArrowUp,
  Brain,
  Check,
  Circle,
  ExternalLink,
  History,
  LoaderCircle,
  Map as MapIcon,
  MessageSquarePlus,
  Search,
  ShieldCheck,
} from 'lucide-react'
import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { Link, useLocation, useNavigate } from 'react-router'

import { ApiError, studyApi } from '../../api/client'
import type { Citation, CitationSource, ConversationRecord, QueryConceptContext, QuerySnapshot } from '../../api/types'
import { useWorkspace } from '../../app/WorkspaceContext'
import { ErrorNotice } from '../../components/ui/ErrorNotice'
import { PageHeader } from '../../components/ui/PageHeader'
import { StatusBadge } from '../../components/ui/StatusBadge'
import { SourceViewer } from '../source-viewer/SourceViewer'
import { formatSourceLocator } from '../source-viewer/sourceLocator'
import { LearnerMemoryModal } from './LearnerMemoryModal'
import { isTerminal, queryRefetchInterval, type QueryStreamConnection } from './queryPolling'

const stages = [
  { key: 'retrieval', label: '检索课程资料' },
  { key: 'generation', label: '生成回答' },
  { key: 'validation', label: '校验回答' },
] as const

interface SuggestedQueryDraft {
  question: string
  conceptContext?: QueryConceptContext
}

interface CitationRequest {
  courseId: string
  conversationId: string | null
  queryId: string
  citationId: string
  requestId: number
}

function conceptContextFromRouteState(value: unknown): QueryConceptContext | undefined {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return undefined
  const candidate = value as Record<string, unknown>
  const label = typeof candidate.label === 'string' ? candidate.label.trim() : ''
  if (!label || label.length > 1024 || !Array.isArray(candidate.anchors)) return undefined
  if (candidate.anchors.length === 0 || candidate.anchors.length > 4) return undefined
  const anchors = candidate.anchors.flatMap((value) => {
    if (typeof value !== 'object' || value === null || Array.isArray(value)) return []
    const anchor = value as Record<string, unknown>
    if (
      typeof anchor.document_id !== 'string' ||
      typeof anchor.revision_id !== 'string' ||
      typeof anchor.chunk_id !== 'string' ||
      !anchor.document_id.trim() ||
      !anchor.revision_id.trim() ||
      !anchor.chunk_id.trim()
    )
      return []
    return [
      {
        document_id: anchor.document_id,
        revision_id: anchor.revision_id,
        chunk_id: anchor.chunk_id,
      },
    ]
  })
  if (anchors.length !== candidate.anchors.length) return undefined
  if (new Set(anchors.map((anchor) => anchor.chunk_id)).size !== anchors.length) return undefined
  return { label, anchors }
}

function suggestedQueryFromRouteState(state: unknown): SuggestedQueryDraft | null {
  if (typeof state !== 'object' || state === null || Array.isArray(state)) return null
  const candidate = state as Record<string, unknown>
  if (candidate.startNewConversation !== true || typeof candidate.suggestedQuestion !== 'string') {
    return null
  }
  const suggestedQuestion = candidate.suggestedQuestion.trim()
  if (suggestedQuestion.length === 0 || suggestedQuestion.length > 2000) return null
  const conceptContext = conceptContextFromRouteState(candidate.conceptContext)
  return {
    question: suggestedQuestion,
    ...(conceptContext ? { conceptContext } : {}),
  }
}

function activeStageIndex(snapshot: QuerySnapshot | undefined): number {
  if (!snapshot) return -1
  const stage = snapshot.status
  if (stage.includes('retriev')) return 0
  if (stage.includes('generat')) return 1
  if (stage.includes('validat')) return 2
  return isTerminal(snapshot) ? 3 : 0
}

function CitationButton({ citation, onOpen }: { citation: Citation; onOpen: () => void }) {
  return (
    <button className="citation-button" onClick={onOpen} type="button">
      <span>{citation.document_name}</span>
      <small>{formatSourceLocator(citation.locator)}</small>
      <ExternalLink aria-hidden="true" size={14} />
    </button>
  )
}

function queryTimeLabel(createdAt: string): string {
  const date = new Date(createdAt)
  if (Number.isNaN(date.getTime())) return ''
  return new Intl.DateTimeFormat('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date)
}

function questionTitle(question: string): string {
  const normalized = question.trim().replaceAll(/\s+/g, ' ')
  return normalized.length <= 60 ? normalized : `${normalized.slice(0, 59).trimEnd()}…`
}

function refusalLabel(code: string | undefined): string {
  if (code === 'INDEX_UNAVAILABLE') return '索引未就绪'
  if (code === 'NO_CANDIDATES') return '未找到相关内容'
  if (code === 'LOW_RELEVANCE') return '相关度不足'
  if (code === 'COURSE_SOURCE_REQUIRED') return '需要课程来源'
  if (code === 'GENERAL_KNOWLEDGE_UNSUITABLE') return '不适合通识回答'
  if (code === 'GENERAL_PROVIDER_UNAVAILABLE') return '通识回答不可用'
  return '依据不足'
}

function upsertConversation(
  conversations: ConversationRecord[] | undefined,
  conversation: ConversationRecord,
): ConversationRecord[] {
  return [conversation, ...(conversations ?? []).filter((item) => item.id !== conversation.id)].toSorted(
    (left, right) => Date.parse(right.updated_at) - Date.parse(left.updated_at),
  )
}

function QueryTurn({
  initialSnapshot,
  onOpenCitation,
}: {
  initialSnapshot: QuerySnapshot
  onOpenCitation: (queryId: string, citationId: string) => void
}) {
  const queryClient = useQueryClient()
  const [streamConnection, setStreamConnection] = useState<Exclude<QueryStreamConnection, 'connecting'>>('reconnecting')
  const query = useQuery({
    queryKey: ['query', initialSnapshot.id],
    queryFn: () => studyApi.getQuery(initialSnapshot.id),
    enabled: !isTerminal(initialSnapshot),
    initialData: initialSnapshot,
    refetchInterval: (current) => queryRefetchInterval(current.state.data, streamConnection),
  })
  const snapshot = initialSnapshot.status === 'invalidated' ? initialSnapshot : query.data
  const streamActive = !isTerminal(snapshot)

  useEffect(() => {
    if (initialSnapshot.status !== 'invalidated') return
    queryClient.setQueryData<QuerySnapshot>(['query', initialSnapshot.id], initialSnapshot)
  }, [initialSnapshot, queryClient])

  useEffect(() => {
    queryClient.setQueryData<QuerySnapshot[]>(['conversation-queries', snapshot.conversation_id], (current = []) => {
      const exists = current.some((item) => item.id === snapshot.id)
      const updated = exists
        ? current.map((item) => (item.id === snapshot.id ? snapshot : item))
        : [...current, snapshot]
      return updated.toSorted((left, right) => Date.parse(left.created_at) - Date.parse(right.created_at))
    })
  }, [queryClient, snapshot])

  useEffect(() => {
    if (!streamActive) return
    const refresh = () => {
      void queryClient.invalidateQueries({ queryKey: ['query', snapshot.id] })
    }
    const markOpenAndRefresh = () => {
      setStreamConnection('open')
      refresh()
    }
    const markReconnectingAndRefresh = () => {
      setStreamConnection('reconnecting')
      refresh()
    }
    return studyApi.subscribe(
      `/queries/${snapshot.id}/events`,
      markOpenAndRefresh,
      markReconnectingAndRefresh,
      markOpenAndRefresh,
    )
  }, [queryClient, snapshot.id, streamActive])

  const answer = snapshot.answer
  const stageIndex = activeStageIndex(snapshot)
  const snapshotFailure = snapshot.status === 'failed' ? (snapshot.failure_code ?? 'QUERY_FAILED') : null
  const snapshotProviderError = snapshotFailure?.startsWith('PROVIDER_') === true

  return (
    <div className="qa-turn" data-status={snapshot.status}>
      <article className="question-entry">
        <span>问题</span>
        <p>{snapshot.question}</p>
      </article>
      {!isTerminal(snapshot) ? (
        <ol className="answer-stages" aria-label={`${snapshot.question}的回答进度`}>
          {stages.map(({ key, label }, index) => {
            const complete = stageIndex > index
            const active = stageIndex === index
            return (
              <li className={active ? 'is-active' : complete ? 'is-complete' : ''} key={key}>
                {complete ? (
                  <Check aria-hidden="true" size={15} />
                ) : active ? (
                  <LoaderCircle aria-hidden="true" className="spin" size={15} />
                ) : (
                  <Circle aria-hidden="true" size={15} />
                )}
                <span>{label}</span>
              </li>
            )
          })}
        </ol>
      ) : null}
      {answer?.status === 'answered' ? (
        <article className="answer-entry">
          <header>
            {answer.answer_basis === 'ai_general_knowledge' ? (
              <StatusBadge tone="warning">AI 通识回答</StatusBadge>
            ) : (
              <StatusBadge tone="success">已有课程来源</StatusBadge>
            )}
          </header>
          {answer.answer_basis === 'ai_general_knowledge' ? (
            <p className="answer-basis-note">未找到可验证的课程来源。以下内容由 AI 根据通用知识生成，仅作补充参考。</p>
          ) : null}
          <div className="answer-markdown">{answer.answer_markdown}</div>
          <div className="claim-list">
            {answer.claims.map((claim) => (
              <section className="claim" key={claim.id}>
                <p>{claim.text}</p>
                <div className="citation-list">
                  {claim.citation_ids.map((citationId) => {
                    const citation = answer.citations.find((item) => item.id === citationId)
                    return citation ? (
                      <CitationButton
                        citation={citation}
                        key={citation.id}
                        onOpen={() => onOpenCitation(snapshot.id, citation.id)}
                      />
                    ) : null
                  })}
                </div>
              </section>
            ))}
          </div>
        </article>
      ) : null}
      {answer?.status === 'abstained' ? (
        <article className="abstained-entry">
          <ShieldCheck aria-hidden="true" size={20} />
          <div>
            <StatusBadge tone="warning">{refusalLabel(answer.refusal?.code)}</StatusBadge>
            <p>
              {answer.refusal?.message === 'evidence is insufficient'
                ? '当前课程资料没有足够依据回答该问题。'
                : (answer.refusal?.message ?? '当前课程资料没有足够依据回答该问题。')}
            </p>
          </div>
        </article>
      ) : null}
      {snapshot.status === 'invalidated' ? (
        <article className="abstained-entry">
          <AlertCircle aria-hidden="true" size={20} />
          <div>
            <StatusBadge tone="warning">来源已失效</StatusBadge>
            <p>这条回答依赖的资料已删除或更换，请重新提问。</p>
          </div>
        </article>
      ) : null}
      {snapshot.status === 'answered' || snapshot.status === 'abstained' ? (
        <p className="qa-turn__map-link">
          <Link className="button button--small" to={`/semantic-map?query=${snapshot.id}`}>
            <MapIcon aria-hidden="true" size={14} />
            在语义地图中查看
          </Link>
        </p>
      ) : null}
      {snapshotFailure ? (
        <div className="provider-gate" role="alert">
          <AlertCircle aria-hidden="true" size={18} />
          <div>
            <strong>{snapshotProviderError ? 'Provider 调用失败' : '回答失败'}</strong>
            <p>{snapshotFailure}</p>
          </div>
        </div>
      ) : null}
      {query.isError ? <ErrorNotice error={query.error} title="无法更新回答状态" /> : null}
    </div>
  )
}

export function QAPage() {
  const { courseId, capabilities, capabilitiesError, capabilitiesLoading } = useWorkspace()
  const queryClient = useQueryClient()
  const location = useLocation()
  const navigate = useNavigate()
  const routeDraft = useMemo(() => suggestedQueryFromRouteState(location.state), [location.state])
  const [draft, setDraft] = useState<SuggestedQueryDraft>(() => routeDraft ?? { question: '' })
  const { question, conceptContext } = draft
  const [requestedConversationId, setRequestedConversationId] = useState<string | null | undefined>(() =>
    routeDraft === null ? undefined : null,
  )
  const [memoryOpen, setMemoryOpen] = useState(false)
  const [source, setSource] = useState<{
    courseId: string
    conversationId: string | null
    queryId: string
    value: CitationSource
  } | null>(null)
  const [citationError, setCitationError] = useState<{
    courseId: string
    conversationId: string | null
    error: unknown
  } | null>(null)
  const citationRequestId = useRef(0)
  const threadEndRef = useRef<HTMLDivElement>(null)
  const providerReady = capabilities?.provider.status === 'available'

  useEffect(() => {
    if (routeDraft === null) return
    void navigate(
      {
        pathname: location.pathname,
        search: location.search,
        hash: location.hash,
      },
      { replace: true, state: null },
    )
  }, [location.hash, location.pathname, location.search, navigate, routeDraft])

  const conversations = useQuery({
    queryKey: ['conversations', courseId],
    queryFn: () => studyApi.listConversations(courseId),
  })
  const conversationStateReady = conversations.isSuccess
  const conversationEntries = useMemo(
    () =>
      (conversations.data ?? [])
        .filter((item) => item.course_id === courseId)
        .toSorted((left, right) => Date.parse(right.updated_at) - Date.parse(left.updated_at)),
    [conversations.data, courseId],
  )
  const latestConversationId = conversationEntries[0]?.id ?? null
  const requestedConversationAvailable = conversationEntries.some((item) => item.id === requestedConversationId)
  const conversationId =
    requestedConversationId === undefined
      ? latestConversationId
      : requestedConversationId === null
        ? null
        : requestedConversationAvailable
          ? requestedConversationId
          : latestConversationId
  const selectedConversation = conversationEntries.find((item) => item.id === conversationId)

  useEffect(() => () => {
    // Invalidate work when its course/conversation leaves the view or the page unmounts.
    citationRequestId.current += 1
  }, [courseId, conversationId])

  const conversationQueries = useQuery({
    queryKey: ['conversation-queries', conversationId],
    queryFn: () => studyApi.listConversationQueries(conversationId ?? ''),
    enabled: conversationId !== null,
    staleTime: 5_000,
  })
  const conversationHistoryReady = conversationId === null || conversationQueries.isSuccess
  const turns = useMemo(
    () =>
      (conversationQueries.data ?? [])
        .filter((item) => item.conversation_id === conversationId)
        .toSorted((left, right) => Date.parse(left.created_at) - Date.parse(right.created_at)),
    [conversationId, conversationQueries.data],
  )

  const createConversation = useMutation({
    mutationFn: () => studyApi.createConversation(courseId),
    onSuccess: (conversation) => {
      queryClient.setQueryData<ConversationRecord[]>(['conversations', courseId], (current) =>
        upsertConversation(current, conversation),
      )
      queryClient.setQueryData(['conversation-queries', conversation.id], [])
      setRequestedConversationId(conversation.id)
      closeSource()
    },
  })

  const createQuery = useMutation({
    mutationFn: async ({ prompt, draft: submittedDraft }: { prompt: string; draft: SuggestedQueryDraft }) => {
      const targetConversation = selectedConversation
      const context = submittedDraft.conceptContext
      const snapshot = context
        ? await studyApi.createQuery(courseId, prompt, targetConversation?.id, context)
        : targetConversation
          ? await studyApi.createQuery(courseId, prompt, targetConversation.id)
          : await studyApi.createQuery(courseId, prompt)
      return { conversation: targetConversation, prompt, snapshot }
    },
    onSuccess: ({ conversation, prompt, snapshot }, { draft: submittedDraft }) => {
      const baseConversation: ConversationRecord = conversation ?? {
        id: snapshot.conversation_id,
        course_id: snapshot.course_id,
        title: questionTitle(prompt),
        turn_count: 0,
        latest_query_id: null,
        latest_question: null,
        created_at: snapshot.created_at,
        updated_at: snapshot.created_at,
      }
      const updatedConversation: ConversationRecord = {
        ...baseConversation,
        title:
          baseConversation.turn_count === 0 && baseConversation.title === '新会话'
            ? questionTitle(prompt)
            : baseConversation.title,
        turn_count: baseConversation.turn_count + 1,
        latest_query_id: snapshot.id,
        latest_question: snapshot.question,
        updated_at: snapshot.created_at,
      }
      queryClient.setQueryData<ConversationRecord[]>(['conversations', courseId], (current) =>
        upsertConversation(current, updatedConversation),
      )
      queryClient.setQueryData(['query', snapshot.id], snapshot)
      queryClient.setQueryData<QuerySnapshot[]>(['conversation-queries', snapshot.conversation_id], (current = []) =>
        [...current.filter((item) => item.id !== snapshot.id), snapshot].toSorted(
          (left, right) => Date.parse(left.created_at) - Date.parse(right.created_at),
        ),
      )
      setRequestedConversationId(snapshot.conversation_id)
      // Keep edits made while this request was pending, including their concept anchors.
      setDraft((current) => current === submittedDraft ? { question: '' } : current)
    },
  })

  const citationMutation = useMutation({
    mutationFn: ({ queryId, citationId }: CitationRequest) =>
      studyApi.getCitation(queryId, citationId),
    onSuccess: (value, variables) => {
      if (variables.requestId !== citationRequestId.current) return
      setSource({
        courseId: variables.courseId,
        conversationId: variables.conversationId,
        queryId: variables.queryId,
        value,
      })
    },
    onError: (error, variables) => {
      if (variables.requestId !== citationRequestId.current) return
      setCitationError({
        courseId: variables.courseId,
        conversationId: variables.conversationId,
        error,
      })
    },
  })

  const closeSource = () => {
    citationRequestId.current += 1
    setSource(null)
    setCitationError(null)
    citationMutation.reset()
  }

  const openCitation = (queryId: string, citationId: string) => {
    const requestId = ++citationRequestId.current
    setCitationError(null)
    citationMutation.mutate({ courseId, conversationId, queryId, citationId, requestId })
  }

  const latestTurnId = turns.at(-1)?.id
  useEffect(() => {
    if (!latestTurnId) return
    requestAnimationFrame(() => threadEndRef.current?.scrollIntoView?.({ block: 'nearest' }))
  }, [conversationId, latestTurnId])

  const providerError =
    createQuery.error instanceof ApiError &&
    ['PROVIDER_NOT_CONFIGURED', 'PROVIDER_TIMEOUT', 'PROVIDER_UNAVAILABLE', 'PROVIDER_RATE_LIMITED'].includes(
      createQuery.error.problem.code,
    )

  const submit = (event: FormEvent) => {
    event.preventDefault()
    const prompt = question.trim()
    if (
      !providerReady ||
      !prompt ||
      !conversationStateReady ||
      !conversationHistoryReady ||
      createQuery.isPending ||
      createConversation.isPending
    )
      return
    closeSource()
    createQuery.reset()
    createQuery.mutate({ prompt, draft })
  }

  return (
    <div className="page page--qa">
      <PageHeader kicker="QA" meta="回答只使用当前课程的活动来源" title="课程问答" />
      {!capabilitiesLoading && !providerReady ? (
        <div className="provider-gate" role="status">
          <AlertCircle aria-hidden="true" size={18} />
          <div>
            <strong>{capabilitiesError ? 'Provider 状态不可用' : 'Provider 未配置'}</strong>
            <p>资料浏览保持可用，问答提交已关闭。</p>
          </div>
        </div>
      ) : null}
      <section aria-labelledby="qa-conversations-title" className="qa-conversations">
        <div className="qa-conversations__heading">
          <History aria-hidden="true" size={16} />
          <h2 id="qa-conversations-title">会话</h2>
          {conversations.isFetching ? <span>正在同步</span> : null}
          <button
            className="button button--small qa-conversations__memory"
            onClick={() => setMemoryOpen(true)}
            type="button"
          >
            <Brain aria-hidden="true" size={15} />
            学习记忆
          </button>
          <button
            className="button button--small qa-conversations__new"
            disabled={!conversationStateReady || createConversation.isPending || createQuery.isPending}
            onClick={() => {
              closeSource()
              createConversation.mutate()
            }}
            type="button"
          >
            {createConversation.isPending ? (
              <LoaderCircle aria-hidden="true" className="spin" size={15} />
            ) : (
              <MessageSquarePlus aria-hidden="true" size={15} />
            )}
            新建会话
          </button>
        </div>
        {conversations.isError ? (
          <ErrorNotice error={conversations.error} title="无法加载会话" />
        ) : conversations.isPending ? (
          <p className="qa-conversations__empty">正在加载会话</p>
        ) : conversationEntries.length === 0 ? (
          <p className="qa-conversations__empty">暂无会话，直接提问即可开始</p>
        ) : (
          <ol aria-label="问答会话" className="qa-conversations__list">
            {conversationEntries.map((conversation) => (
              <li key={conversation.id}>
                <button
                  aria-current={conversation.id === conversationId ? 'true' : undefined}
                  className={
                    conversation.id === conversationId ? 'qa-conversations__item is-active' : 'qa-conversations__item'
                  }
                  disabled={createQuery.isPending}
                  onClick={() => {
                    setRequestedConversationId(conversation.id)
                    closeSource()
                  }}
                  type="button"
                >
                  <span>{conversation.title}</span>
                  <small>
                    {conversation.turn_count} 轮
                    {queryTimeLabel(conversation.updated_at) ? ` · ${queryTimeLabel(conversation.updated_at)}` : ''}
                  </small>
                  {conversation.latest_question ? <em>{conversation.latest_question}</em> : null}
                </button>
              </li>
            ))}
          </ol>
        )}
        {createConversation.isError ? <ErrorNotice error={createConversation.error} title="无法新建会话" /> : null}
      </section>
      <section
        aria-label={selectedConversation ? `${selectedConversation.title}消息` : '会话消息'}
        aria-live="polite"
        className="qa-thread"
      >
        {conversations.isPending ? (
          <div className="qa-empty">
            <LoaderCircle aria-hidden="true" className="spin" size={26} />
            <h3>正在加载会话</h3>
          </div>
        ) : conversationQueries.isError ? (
          <ErrorNotice error={conversationQueries.error} title="无法加载会话内容" />
        ) : conversationId !== null && conversationQueries.isPending ? (
          <div className="qa-empty">
            <LoaderCircle aria-hidden="true" className="spin" size={26} />
            <h3>正在加载会话</h3>
          </div>
        ) : turns.length === 0 ? (
          <div className="qa-empty">
            <Search aria-hidden="true" size={26} />
            <h3>{conversationId ? '在此会话中提出第一个问题' : '输入第一个问题开始会话'}</h3>
          </div>
        ) : (
          turns.map((snapshot) => (
            <QueryTurn
              initialSnapshot={snapshot}
              key={snapshot.id}
              onOpenCitation={openCitation}
            />
          ))
        )}
        {providerError ? (
          <ErrorNotice error={createQuery.error} title="Provider 调用失败" />
        ) : createQuery.isError ? (
          <ErrorNotice error={createQuery.error} title="问题未提交" />
        ) : null}
        {citationError?.courseId === courseId && citationError.conversationId === conversationId ? (
          <ErrorNotice error={citationError.error} title="来源不可用" />
        ) : null}
        <div aria-hidden="true" ref={threadEndRef} />
      </section>
      <form className="question-composer" onSubmit={submit}>
        <label className="sr-only" htmlFor="course-question">
          课程问题
        </label>
        <textarea
          disabled={!providerReady || capabilitiesLoading}
          id="course-question"
          maxLength={2000}
          onChange={(event) => {
            const value = event.target.value
            setDraft({
              question: value,
              conceptContext: conceptContext && value.toLocaleLowerCase().includes(conceptContext.label.toLocaleLowerCase())
                ? conceptContext
                : undefined,
            })
          }}
          placeholder={providerReady ? '输入课程问题' : 'Provider 不可用'}
          rows={2}
          value={question}
        />
        <button
          aria-label="提交问题"
          className="composer-submit"
          disabled={
            !providerReady ||
            !question.trim() ||
            !conversationStateReady ||
            !conversationHistoryReady ||
            createQuery.isPending ||
            createConversation.isPending
          }
          type="submit"
        >
          {createQuery.isPending ? (
            <LoaderCircle aria-hidden="true" className="spin" size={18} />
          ) : (
            <ArrowUp aria-hidden="true" size={18} />
          )}
        </button>
      </form>
      <SourceViewer
        onClose={closeSource}
        source={source?.courseId === courseId && source.conversationId === conversationId ? source.value : null}
      />
      <LearnerMemoryModal courseId={courseId} onClose={() => setMemoryOpen(false)} open={memoryOpen} />
    </div>
  )
}
