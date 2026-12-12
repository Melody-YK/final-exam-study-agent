import { describe, expect, it } from 'vitest'

import type { SemanticMapResponse } from '../../api/types'
import { SemanticMapResponseError, validateSemanticMapResponse } from './semanticMapApi'

const ready: SemanticMapResponse = {
  course_id: 'course-1',
  status: 'ready',
  version_id: 'version-1',
  source_fingerprint: 'a'.repeat(64),
  point_count: 1,
  bounds: { min_x: 0, max_x: 0, min_y: 0, max_y: 0 },
  algorithm: 'deterministic',
  algorithm_version: 'semantic-map-projection-v2',
  parameters: {},
  random_seed: null,
  embedding_model_id: 'model-1',
  embedding_provider: 'provider',
  embedding_model: 'embedding',
  dimensions: 3,
  points: [
    {
      chunk_id: 'chunk-1',
      revision_id: 'revision-1',
      document_id: 'document-1',
      document_name: 'lecture.pdf',
      x: 0,
      y: 0,
      locator_kind: 'page',
      page_ordinal: 1,
      chunk_ordinal: 1,
      section_path: ['Memory'],
      excerpt: 'Virtual memory',
      content_sha256: 'b'.repeat(64),
    },
  ],
}

describe('validateSemanticMapResponse', () => {
  it('accepts a complete ready response', () => {
    expect(validateSemanticMapResponse(ready)).toEqual(ready)
  })

  it('rejects non-finite coordinates', () => {
    const malformed = structuredClone(ready)
    malformed.points![0]!.x = Number.NaN
    expect(() => validateSemanticMapResponse(malformed)).toThrow(SemanticMapResponseError)
  })

  it('rejects stale responses that expose historical points', () => {
    const malformed = { ...ready, status: 'stale' as const }
    expect(() => validateSemanticMapResponse(malformed)).toThrow(SemanticMapResponseError)
  })

  it('rejects not_ready responses without a stable reason code', () => {
    const malformed = {
      ...ready,
      status: 'not_ready' as const,
      version_id: null,
      source_fingerprint: null,
      point_count: 0,
      bounds: null,
      algorithm: null,
      algorithm_version: null,
      embedding_model_id: null,
      dimensions: null,
      points: [],
    }
    expect(() => validateSemanticMapResponse(malformed)).toThrow(SemanticMapResponseError)
    expect(
      validateSemanticMapResponse({
        ...malformed,
        reason_code: 'SEMANTIC_MAP_NOT_BUILT',
      }).reason_code,
    ).toBe('SEMANTIC_MAP_NOT_BUILT')
  })
})
