import type {
  KnowledgeDictionaryEntry,
  KnowledgeDictionaryJob,
  KnowledgeDictionaryVersionList,
} from '../../api/types'

export class KnowledgeDictionaryApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly code?: string,
    readonly retryable = false,
  ) {
    super(message)
    this.name = 'KnowledgeDictionaryApiError'
  }
}

export class KnowledgeDictionaryNotGenerated extends KnowledgeDictionaryApiError {
  constructor(message = '词典条目尚未生成') {
    super(404, message, 'KNOWLEDGE_DICTIONARY_ENTRY_NOT_GENERATED')
    this.name = 'KnowledgeDictionaryNotGenerated'
  }
}

type RequestOptions = { signal?: AbortSignal }

async function requestJson<T>(
  path: string,
  init: RequestInit = {},
  validate: (value: unknown) => value is T,
): Promise<T> {
  const response = await fetch(path, {
    credentials: 'include',
    headers: {
      Accept: 'application/json',
      ...(init.body ? { 'Content-Type': 'application/json' } : {}),
      ...init.headers,
    },
    ...init,
  })
  if (!response.ok) {
    let message = '词典请求失败。'
    let code: string | undefined
    let retryable = false
    try {
      const problem = (await response.json()) as {
        code?: unknown
        detail?: unknown
        title?: unknown
        retryable?: unknown
      }
      code = typeof problem.code === 'string' ? problem.code : undefined
      retryable = problem.retryable === true
      if (typeof problem.detail === 'string' && problem.detail.trim()) message = problem.detail
      else if (typeof problem.title === 'string' && problem.title.trim()) message = problem.title
    } catch {
      // Keep the stable local error when the response is not JSON.
    }
    if (code === 'KNOWLEDGE_DICTIONARY_ENTRY_NOT_GENERATED') {
      throw new KnowledgeDictionaryNotGenerated(message)
    }
    throw new KnowledgeDictionaryApiError(response.status, message, code, retryable)
  }
  const body: unknown = await response.json()
  if (!validate(body)) {
    throw new KnowledgeDictionaryApiError(502, '词典响应格式无效。')
  }
  return body
}

function isEntry(value: unknown): value is KnowledgeDictionaryEntry {
  if (typeof value !== 'object' || value === null) return false
  const candidate = value as Partial<KnowledgeDictionaryEntry>
  return (
    typeof candidate.id === 'string' &&
    typeof candidate.concept_key === 'string' &&
    typeof candidate.version === 'number' &&
    typeof candidate.stale === 'boolean' &&
    Array.isArray(candidate.claims)
  )
}

function isJob(value: unknown): value is KnowledgeDictionaryJob {
  if (typeof value !== 'object' || value === null) return false
  const candidate = value as Partial<KnowledgeDictionaryJob>
  return (
    typeof candidate.id === 'string' &&
    typeof candidate.status === 'string' &&
    typeof candidate.completed_count === 'number' &&
    typeof candidate.failed_count === 'number'
  )
}

function isLatestJob(value: unknown): value is KnowledgeDictionaryJob | null {
  return value === null || isJob(value)
}

function isVersionList(value: unknown): value is KnowledgeDictionaryVersionList {
  if (typeof value !== 'object' || value === null) return false
  const candidate = value as Partial<KnowledgeDictionaryVersionList>
  return typeof candidate.concept_key === 'string' && Array.isArray(candidate.versions)
}

function entryPath(courseId: string, conceptKey: string, version?: number): string {
  const base = `/api/v1/courses/${encodeURIComponent(courseId)}/knowledge-dictionary/entries/${encodeURIComponent(conceptKey)}`
  return version ? `${base}?version=${version}` : base
}

function jobsPath(courseId: string, suffix = ''): string {
  return `/api/v1/courses/${encodeURIComponent(courseId)}/knowledge-dictionary/jobs${suffix}`
}

async function getEntry(
  courseId: string,
  conceptKey: string,
  options: RequestOptions & { version?: number } = {},
): Promise<KnowledgeDictionaryEntry> {
  return requestJson(entryPath(courseId, conceptKey, options.version), { signal: options.signal }, isEntry)
}

async function listVersions(
  courseId: string,
  conceptKey: string,
  options: RequestOptions = {},
): Promise<KnowledgeDictionaryVersionList> {
  return requestJson(
    `${entryPath(courseId, conceptKey)}/versions`,
    { signal: options.signal },
    isVersionList,
  )
}

async function getLatestJob(
  courseId: string,
  options: RequestOptions = {},
): Promise<KnowledgeDictionaryJob | null> {
  return requestJson(jobsPath(courseId, '/latest'), { signal: options.signal }, isLatestJob)
}

async function getJob(
  courseId: string,
  jobId: string,
  options: RequestOptions = {},
): Promise<KnowledgeDictionaryJob> {
  return requestJson(jobsPath(courseId, `/${encodeURIComponent(jobId)}`), { signal: options.signal }, isJob)
}

async function createJob(
  courseId: string,
  conceptKeys: string[],
  options: RequestOptions = {},
): Promise<KnowledgeDictionaryJob> {
  return requestJson(
    jobsPath(courseId),
    {
      method: 'POST',
      body: JSON.stringify({ concept_keys: conceptKeys }),
      signal: options.signal,
    },
    isJob,
  )
}

export const knowledgeDictionaryApi = {
  createJob,
  getEntry,
  getJob,
  getLatestJob,
  listVersions,
}
