import { screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { KnowledgeDictionaryEntry, KnowledgeDictionaryJob } from '../../api/types'
import { renderInWorkspace } from '../../test/render'
import { KnowledgeDictionaryBuildPanel } from './KnowledgeDictionaryBuildPanel'

function job(overrides: Partial<KnowledgeDictionaryJob> = {}): KnowledgeDictionaryJob {
  return {
    id: 'job-1',
    status: 'pending',
    source_fingerprint: 'a'.repeat(64),
    requested_count: 3,
    completed_count: 0,
    failed_count: 0,
    attempt_count: 0,
    failure_code: null,
    runner_enabled: true,
    created_at: '2026-11-15T00:00:00Z',
    updated_at: '2026-11-15T00:00:00Z',
    completed_at: null,
    ...overrides,
  }
}

function entry(overrides: Partial<KnowledgeDictionaryEntry> = {}): KnowledgeDictionaryEntry {
  return {
    id: 'entry-1',
    course_id: 'course-1',
    concept_key: 'concept:process',
    version: 2,
    status: 'active',
    stale: false,
    source_fingerprint: 'b'.repeat(64),
    prompt_version: 'knowledge-dictionary-v1',
    provider_alias: 'deepseek',
    provider_model: 'cheap-model',
    usage: {},
    failure_code: null,
    failure_summary: null,
    created_at: '2026-11-15T00:00:00Z',
    updated_at: '2026-11-15T00:00:00Z',
    activated_at: '2026-11-15T00:00:00Z',
    claims: [],
    ...overrides,
  }
}

describe('KnowledgeDictionaryBuildPanel', () => {
  it('requires an explicit click before starting generation', async () => {
    const onBuild = vi.fn()
    const { user } = renderInWorkspace(<KnowledgeDictionaryBuildPanel pending={false} onBuild={onBuild} />)

    expect(screen.getByText('尚未生成结构化定义。当前页面只展示真实课件摘录。')).toBeInTheDocument()
    expect(screen.getByText('只处理当前概念，不会打开页面时自动调用模型。')).toBeInTheDocument()
    expect(onBuild).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: '补全当前概念' }))
    expect(onBuild).toHaveBeenCalledTimes(1)
  })

  it('shows active job progress and warns when the runner is disabled', () => {
    renderInWorkspace(
      <KnowledgeDictionaryBuildPanel
        job={job({ status: 'running', completed_count: 1, runner_enabled: false })}
        pending={false}
        onBuild={vi.fn()}
      />,
    )

    expect(screen.getByText('正在生成')).toBeInTheDocument()
    expect(screen.getByText('完成 1 / 3')).toBeInTheDocument()
    expect(screen.getByText('后台 runner 未启用，任务会保持在队列中。')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '补全当前概念' })).toBeDisabled()
  })

  it('keeps the old version visible when it is stale and offers regeneration', () => {
    renderInWorkspace(
      <KnowledgeDictionaryBuildPanel entry={entry({ stale: true })} pending={false} onBuild={vi.fn()} />,
    )

    expect(screen.getByText('当前版本 v2，来源已变化，需要重新补全')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '重新补全当前概念' })).toBeEnabled()
  })

  it('lists immutable versions and lets the reader inspect one', async () => {
    const onViewVersion = vi.fn()
    const { user } = renderInWorkspace(
      <KnowledgeDictionaryBuildPanel
        entry={entry()}
        onBuild={vi.fn()}
        onViewVersion={onViewVersion}
        pending={false}
        versions={[
          {
            id: 'entry-2',
            version: 2,
            status: 'active',
            stale: false,
            provider_model: 'cheap-model',
            created_at: '2026-11-15T00:00:00Z',
            activated_at: '2026-11-15T00:00:00Z',
          },
          {
            id: 'entry-1',
            version: 1,
            status: 'superseded',
            stale: true,
            provider_model: 'cheap-model',
            created_at: '2026-11-14T00:00:00Z',
            activated_at: null,
          },
        ]}
        viewVersion={2}
      />,
    )

    const select = screen.getByRole('combobox', { name: '词典版本' })
    await user.selectOptions(select, '1')
    expect(onViewVersion).toHaveBeenCalledWith(1)
    expect(screen.getByRole('option', { name: 'v1 · superseded · 来源已变化' })).toBeInTheDocument()
  })

  it('shows a recoverable mutation error', () => {
    renderInWorkspace(
      <KnowledgeDictionaryBuildPanel
        mutationError={new Error('词典补全未启用')}
        pending={false}
        onBuild={vi.fn()}
      />,
    )

    expect(screen.getByRole('alert')).toHaveTextContent('词典补全未启用')
  })
})
