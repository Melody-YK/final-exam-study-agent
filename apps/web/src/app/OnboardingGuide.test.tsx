import { screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { renderInWorkspace } from '../test/render'
import { OnboardingGuide } from './OnboardingGuide'
import { onboardingSteps } from './onboarding'

function guide(overrides: Partial<Parameters<typeof OnboardingGuide>[0]> = {}) {
  return (
    <>
      <a data-onboarding-target="library" href="/">
        资料
      </a>
      <OnboardingGuide
        minimized={false}
        onClose={vi.fn()}
        onExpand={vi.fn()}
        onFinish={vi.fn()}
        onMinimize={vi.fn()}
        onNavigate={vi.fn()}
        onNext={vi.fn()}
        onPrevious={vi.fn()}
        onSelectStep={vi.fn()}
        open
        stepIndex={0}
        {...overrides}
      />
    </>
  )
}

describe('OnboardingGuide', () => {
  it('opens on the overview and highlights the target navigation item', () => {
    renderInWorkspace(guide())

    const region = screen.getByRole('region', { name: '这个工作区不是聊天框' })
    expect(region).toBeInTheDocument()
    expect(screen.getByText('1 / 6')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '资料' })).toHaveClass(
      'is-onboarding-target',
    )
    expect(screen.getAllByRole('button', { name: /^第 \d 步/ })).toHaveLength(6)
  })

  it('moves through steps and can jump to the feature route', async () => {
    const onMinimize = vi.fn()
    const onNavigate = vi.fn()
    const onNext = vi.fn()
    const onSelectStep = vi.fn()
    const { user } = renderInWorkspace(
      guide({ onMinimize, onNavigate, onNext, onSelectStep }),
    )

    await user.click(screen.getByRole('button', { name: '从资料开始' }))
    expect(onMinimize).toHaveBeenCalledTimes(1)
    expect(onNavigate).toHaveBeenCalledWith(onboardingSteps[0])

    await user.click(screen.getByRole('button', { name: '下一步' }))
    expect(onNext).toHaveBeenCalledTimes(1)

    await user.click(
      screen.getByRole('button', { name: '第 3 步：问答：用问题检验资料' }),
    )
    expect(onSelectStep).toHaveBeenCalledWith(2)
  })

  it('shows a resume dock when minimized and can finish on the last step', async () => {
    const onExpand = vi.fn()
    const onFinish = vi.fn()
    const { user, rerender } = renderInWorkspace(
      guide({ minimized: true, onExpand }),
    )

    expect(screen.queryByRole('region')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '继续新手引导' }))
    expect(onExpand).toHaveBeenCalledTimes(1)

    rerender(guide({ onFinish, stepIndex: onboardingSteps.length - 1 }))
    await user.click(screen.getByRole('button', { name: '完成引导' }))
    expect(onFinish).toHaveBeenCalledTimes(1)
  })

  it('closes with Escape or the skip control and removes the target highlight', async () => {
    const onClose = vi.fn()
    const { user, unmount } = renderInWorkspace(guide({ onClose }))
    const target = screen.getByRole('link', { name: '资料' })
    expect(target).toHaveClass('is-onboarding-target')

    await user.keyboard('{Escape}')
    expect(onClose).toHaveBeenCalledTimes(1)

    await user.click(screen.getByRole('button', { name: '跳过引导' }))
    expect(onClose).toHaveBeenCalledTimes(2)

    unmount()
    expect(target).not.toHaveClass('is-onboarding-target')
  })
})
