import { describe, expect, it, vi } from 'vitest'

import {
  KnowledgeDictionaryApiError,
  KnowledgeDictionaryNotGenerated,
  knowledgeDictionaryApi,
} from './knowledgeDictionaryApi'

const entry = {
  id: 'entry-1',
  course_id: 'course-1',
  concept_key: 'concept:process',
  version: 2,
  status: 'active',
  stale: false,
  source_fingerprint: 'a'.repeat(64),
  prompt_version: 'knowledge-dictionary-v1',
  provider_alias: 'deepseek',
  provider_model: 'cheap-model',
  usage: { input_tokens: 100, output_tokens: 50 },
  failure_code: null,
  failure_summary: null,
  created_at: '2026-11-15T00:00:00Z',
  updated_at: '2026-11-15T00:01:00Z',
  activated_at: '2026-11-15T00:01:00Z',
  claims: [],
}

const job = {
  id: 'job-1',
  status: 'pending',
  source_fingerprint: 'b'.repeat(64),
  requested_count: 1,
  completed_count: 0,
  failed_count: 0,
  attempt_count: 0,
  failure_code: null,
  runner_enabled: true,
  created_at: '2026-11-15T00:00:00Z',
  updated_at: '2026-11-15T00:00:00Z',
  completed_at: null,
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('knowledgeDictionaryApi', () => {
  it('reads a versioned entry with encoded course and concept keys', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(entry))
    vi.stubGlobal('fetch', fetchMock)

    await expect(
      knowledgeDictionaryApi.getEntry('course/1', 'concept:process', { version: 2 }),
    ).resolves.toEqual(entry)
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/courses/course%2F1/knowledge-dictionary/entries/concept%3Aprocess?version=2',
      expect.objectContaining({ credentials: 'include' }),
    )
  })

  it('maps the stable not-generated error to a dedicated error type', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse(
          {
            code: 'KNOWLEDGE_DICTIONARY_ENTRY_NOT_GENERATED',
            title: '词典条目尚未生成',
            status: 404,
          },
          404,
        ),
      ),
    )

    await expect(knowledgeDictionaryApi.getEntry('course-1', 'concept:process')).rejects.toBeInstanceOf(
      KnowledgeDictionaryNotGenerated,
    )
  })

  it('creates a current-concept job and reads the latest job', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(job, 202))
      .mockResolvedValueOnce(jsonResponse(null))
    vi.stubGlobal('fetch', fetchMock)

    await expect(
      knowledgeDictionaryApi.createJob('course-1', ['concept:process']),
    ).resolves.toEqual(job)
    await expect(knowledgeDictionaryApi.getLatestJob('course-1')).resolves.toBeNull()

    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      '/api/v1/courses/course-1/knowledge-dictionary/jobs',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ concept_keys: ['concept:process'] }),
      }),
    )
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      '/api/v1/courses/course-1/knowledge-dictionary/jobs/latest',
      expect.any(Object),
    )
  })

  it('preserves safe API codes and rejects malformed responses', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValueOnce(
        jsonResponse(
          {
            code: 'KNOWLEDGE_DICTIONARY_GENERATION_DISABLED',
            title: '词典补全未启用',
            retryable: false,
          },
          403,
        ),
      ),
    )
    const disabled = await knowledgeDictionaryApi
      .createJob('course-1', ['concept:process'])
      .catch((error: unknown) => error)
    expect(disabled).toBeInstanceOf(KnowledgeDictionaryApiError)
    expect(disabled).toMatchObject({
      status: 403,
      code: 'KNOWLEDGE_DICTIONARY_GENERATION_DISABLED',
      message: '词典补全未启用',
    })

    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(jsonResponse({ id: 'broken' })))
    await expect(knowledgeDictionaryApi.getEntry('course-1', 'concept:process')).rejects.toMatchObject({
      status: 502,
      message: '词典响应格式无效。',
    })
  })
})
