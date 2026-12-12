import {
  ArrowRight,
  Check,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Compass,
  X,
} from 'lucide-react'
import { useEffect } from 'react'
import { useLocation } from 'react-router'

import { onboardingSteps, type OnboardingStep } from './onboarding'

interface OnboardingGuideProps {
  open: boolean
  minimized: boolean
  stepIndex: number
  onClose: () => void
  onFinish: () => void
  onNext: () => void
  onPrevious: () => void
  onSelectStep: (index: number) => void
  onMinimize: () => void
  onExpand: () => void
  onNavigate: (step: OnboardingStep) => void
}

export function OnboardingGuide({
  open,
  minimized,
  stepIndex,
  onClose,
  onFinish,
  onNext,
  onPrevious,
  onSelectStep,
  onMinimize,
  onExpand,
  onNavigate,
}: OnboardingGuideProps) {
  const location = useLocation()
  const step = onboardingSteps[stepIndex] ?? onboardingSteps[0]!
  const isLastStep = stepIndex === onboardingSteps.length - 1
  const isCurrentRoute = location.pathname === step.route

  useEffect(() => {
    if (!open || minimized) return
    const targets = Array.from(
      document.querySelectorAll<HTMLElement>(
        `[data-onboarding-target="${step.target}"]`,
      ),
    )
    for (const target of targets) target.classList.add('is-onboarding-target')
    return () => {
      for (const target of targets) target.classList.remove('is-onboarding-target')
    }
  }, [minimized, open, step.target])

  useEffect(() => {
    if (!open || minimized) return
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [minimized, onClose, open])

  if (!open) return null

  if (minimized) {
    return (
      <div className="onboarding-dock">
        <button
          aria-label="继续新手引导"
          className="onboarding-dock__resume"
          onClick={onExpand}
          type="button"
        >
          <Compass aria-hidden="true" size={17} />
          <span>
            <strong>新手引导</strong>
            <small>
              {stepIndex + 1}/{onboardingSteps.length} · {step.title}
            </small>
          </span>
          <ChevronUp aria-hidden="true" size={16} />
        </button>
        <button
          aria-label="结束新手引导"
          className="onboarding-dock__close"
          onClick={onClose}
          type="button"
        >
          <X aria-hidden="true" size={15} />
        </button>
      </div>
    )
  }

  return (
    <aside
      aria-labelledby="onboarding-guide-title"
      className="onboarding-guide"
      role="region"
    >
      <header className="onboarding-guide__header">
        <div className="onboarding-guide__eyebrow">
          <Compass aria-hidden="true" size={15} />
          <span>新手引导</span>
        </div>
        <button
          aria-label="跳过新手引导"
          className="onboarding-guide__close"
          onClick={onClose}
          title="跳过新手引导"
          type="button"
        >
          <X aria-hidden="true" size={16} />
        </button>
      </header>

      <div className="onboarding-guide__progress" aria-label="新手引导进度">
        {onboardingSteps.map((item, index) => (
          <button
            aria-current={index === stepIndex ? 'step' : undefined}
            aria-label={`第 ${index + 1} 步：${item.title}`}
            className={index === stepIndex ? 'is-active' : index < stepIndex ? 'is-done' : undefined}
            key={item.id}
            onClick={() => onSelectStep(index)}
            type="button"
          >
            <span>{index + 1}</span>
          </button>
        ))}
      </div>

      <div className="onboarding-guide__meta">
        <span>
          {stepIndex + 1} / {onboardingSteps.length}
        </span>
        <span>{step.targetLabel}</span>
        {isCurrentRoute ? (
          <span className="onboarding-guide__arrived">
            <Check aria-hidden="true" size={12} />
            已到达
          </span>
        ) : null}
      </div>

      <div className="onboarding-guide__body">
        <span aria-hidden="true" className="onboarding-guide__number">
          {String(stepIndex + 1).padStart(2, '0')}
        </span>
        <h2 id="onboarding-guide-title">{step.title}</h2>
        <p>{step.summary}</p>
        <ul>
          {step.effects.map((effect) => (
            <li key={effect}>
              <Check aria-hidden="true" size={13} />
              <span>{effect}</span>
            </li>
          ))}
        </ul>
        <div className="onboarding-guide__outcome">
          <strong>做完会看到</strong>
          <span>{step.outcome}</span>
        </div>
        <button
          className="button button--primary onboarding-guide__action"
          onClick={() => {
            onMinimize()
            onNavigate(step)
          }}
          type="button"
        >
          {step.actionLabel}
          <ArrowRight aria-hidden="true" size={15} />
        </button>
      </div>

      <footer className="onboarding-guide__footer">
        <button
          className="onboarding-guide__skip"
          onClick={onClose}
          type="button"
        >
          跳过引导
        </button>
        <div className="onboarding-guide__pager">
          <button
            aria-label="上一步"
            className="onboarding-guide__arrow"
            disabled={stepIndex === 0}
            onClick={onPrevious}
            type="button"
          >
            <ChevronLeft aria-hidden="true" size={16} />
          </button>
          <button
            className="button button--small"
            onClick={isLastStep ? onFinish : onNext}
            type="button"
          >
            {isLastStep ? '完成引导' : '下一步'}
            {isLastStep ? (
              <Check aria-hidden="true" size={14} />
            ) : (
              <ChevronRight aria-hidden="true" size={14} />
            )}
          </button>
        </div>
      </footer>
    </aside>
  )
}
