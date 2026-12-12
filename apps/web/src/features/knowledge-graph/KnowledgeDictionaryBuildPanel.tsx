import { LoaderCircle, RefreshCw } from 'lucide-react'

import type {
  KnowledgeDictionaryEntry,
  KnowledgeDictionaryJob,
  KnowledgeDictionaryVersion,
} from '../../api/types'

const activeStatuses = new Set(['pending', 'running', 'retry_wait'])

const statusLabels: Record<KnowledgeDictionaryJob['status'], string> = {
  pending: '等待后台处理',
  running: '正在生成',
  retry_wait: '等待重试',
  partial_success: '部分完成',
  succeeded: '已完成',
  stale: '来源已变化',
  failed: '生成失败',
  cancelled: '已取消',
}

export function KnowledgeDictionaryBuildPanel({
  entry,
  job,
  jobError,
  mutationError,
  pending,
  onBuild,
  versions,
  viewVersion,
  onViewVersion,
}: {
  entry?: KnowledgeDictionaryEntry
  job?: KnowledgeDictionaryJob | null
  jobError?: unknown
  mutationError?: unknown
  pending: boolean
  onBuild: () => void
  versions?: KnowledgeDictionaryVersion[]
  viewVersion?: number
  onViewVersion?: (version?: number) => void
}) {
  const jobActive = job ? activeStatuses.has(job.status) : false
  const disabled = pending || jobActive
  const error = mutationError ?? jobError
  return (
    <section className="knowledge-dictionary-build" aria-label="词典补全">
      <div>
        <strong>词典补全</strong>
        <p>
          {entry
            ? `当前版本 v${entry.version}${entry.stale ? '，来源已变化，需要重新补全' : ''}`
            : '尚未生成结构化定义。当前页面只展示真实课件摘录。'}
        </p>
      </div>
      {job ? (
        <div className="knowledge-dictionary-build__job" role="status">
          <span>{statusLabels[job.status]}</span>
          <small>
            完成 {job.completed_count} / {job.requested_count}
            {job.failed_count > 0 ? `，失败 ${job.failed_count}` : ''}
          </small>
          {!job.runner_enabled ? <small>后台 runner 未启用，任务会保持在队列中。</small> : null}
        </div>
      ) : null}
      {versions && versions.length > 0 ? (
        <label className="knowledge-dictionary-build__version">
          词典版本
          <select
            onChange={(event) =>
              onViewVersion?.(event.target.value ? Number(event.target.value) : undefined)
            }
            value={viewVersion ?? ''}
          >
            <option value="">当前激活版本</option>
            {versions.map((version) => (
              <option key={version.id} value={version.version}>
                v{version.version} · {version.status}
                {version.stale ? ' · 来源已变化' : ''}
              </option>
            ))}
          </select>
        </label>
      ) : null}
      {error ? (
        <p className="knowledge-dictionary-build__error" role="alert">
          {error instanceof Error ? error.message : '词典补全暂时不可用。'}
        </p>
      ) : null}
      <button className="button button--small" disabled={disabled} onClick={onBuild} type="button">
        {pending || jobActive ? (
          <LoaderCircle aria-hidden="true" className="spin" size={14} />
        ) : (
          <RefreshCw aria-hidden="true" size={14} />
        )}
        {entry ? '重新补全当前概念' : '补全当前概念'}
      </button>
      <small className="knowledge-dictionary-build__note">
        只处理当前概念，不会打开页面时自动调用模型。
      </small>
    </section>
  )
}
