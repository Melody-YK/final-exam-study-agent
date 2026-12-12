import type { SemanticMapPoint, SemanticMapResponse } from '../../api/types'

export class SemanticMapResponseError extends Error {
  constructor(message = '语义地图响应格式无效。') {
    super(message)
    this.name = 'SemanticMapResponseError'
  }
}

export function validateSemanticMapResponse(value: SemanticMapResponse): SemanticMapResponse {
  if (!isObject(value)) throw new SemanticMapResponseError()
  const status = value.status
  if (!['not_ready', 'building', 'ready', 'stale'].includes(status)) {
    throw new SemanticMapResponseError()
  }
  if (typeof value.course_id !== 'string' || !Number.isInteger(value.point_count) || value.point_count < 0) {
    throw new SemanticMapResponseError()
  }
  const points = value.points ?? []
  if (!Array.isArray(points) || !points.every(isSemanticMapPoint)) {
    throw new SemanticMapResponseError()
  }
  if (status === 'ready') {
    if (
      typeof value.version_id !== 'string' ||
      typeof value.source_fingerprint !== 'string' ||
      !isBounds(value.bounds) ||
      typeof value.algorithm !== 'string' ||
      typeof value.algorithm_version !== 'string' ||
      typeof value.embedding_model_id !== 'string' ||
      typeof value.dimensions !== 'number' ||
      value.point_count !== points.length
    ) {
      throw new SemanticMapResponseError()
    }
  } else if (points.length !== 0 || value.point_count !== 0) {
    throw new SemanticMapResponseError()
  }
  if (status === 'not_ready' && typeof value.reason_code !== 'string') {
    throw new SemanticMapResponseError()
  }
  if (value.build !== undefined && value.build !== null && !isBuild(value.build)) {
    throw new SemanticMapResponseError()
  }
  return { ...value, points }
}

function isBuild(value: unknown): boolean {
  if (!isObject(value)) return false
  return (
    typeof value.status === 'string' &&
    ['pending', 'running', 'retry_wait', 'succeeded', 'stale', 'failed', 'cancelled'].includes(value.status) &&
    typeof value.action === 'string' &&
    ['rebuild', 'invalidate_only'].includes(value.action) &&
    typeof value.requested_source_generation === 'number' &&
    typeof value.attempt_count === 'number' &&
    typeof value.updated_at === 'string'
  )
}

function isSemanticMapPoint(value: unknown): value is SemanticMapPoint {
  if (!isObject(value)) return false
  return (
    typeof value.chunk_id === 'string' &&
    typeof value.revision_id === 'string' &&
    typeof value.document_id === 'string' &&
    typeof value.document_name === 'string' &&
    typeof value.x === 'number' &&
    Number.isFinite(value.x) &&
    typeof value.y === 'number' &&
    Number.isFinite(value.y) &&
    typeof value.page_ordinal === 'number' &&
    typeof value.chunk_ordinal === 'number' &&
    typeof value.excerpt === 'string' &&
    Array.isArray(value.section_path)
  )
}

function isBounds(value: unknown): boolean {
  if (!isObject(value)) return false
  return ['min_x', 'max_x', 'min_y', 'max_y'].every(
    (key) => typeof value[key] === 'number' && Number.isFinite(value[key]),
  )
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}
