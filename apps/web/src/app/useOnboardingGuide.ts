import { useMemo, useState } from 'react'

import {
  loadOnboarding,
  onboardingSteps,
  saveOnboarding,
} from './onboarding'

export function useOnboardingGuide(accountId: string | undefined) {
  const initialRecord = useMemo(
    () => (accountId ? loadOnboarding(accountId) : null),
    [accountId],
  )
  const [open, setOpen] = useState(() => Boolean(accountId) && !initialRecord?.completed)
  const [stepIndex, setStepIndex] = useState(() => initialRecord?.step ?? 0)
  const [minimized, setMinimized] = useState(false)

  const persistStep = (nextStep: number, completed?: boolean) => {
    if (!accountId) return
    const existing = loadOnboarding(accountId)
    saveOnboarding(accountId, nextStep, completed ?? existing?.completed === true)
  }

  const openGuide = () => {
    setStepIndex(0)
    setOpen(true)
    setMinimized(false)
    persistStep(0)
  }

  const closeGuide = () => {
    if (accountId) saveOnboarding(accountId, stepIndex, true)
    setOpen(false)
    setMinimized(false)
  }

  const finishGuide = () => {
    if (accountId) saveOnboarding(accountId, onboardingSteps.length - 1, true)
    setOpen(false)
    setMinimized(false)
  }

  const goToStep = (index: number) => {
    const next = Math.max(0, Math.min(onboardingSteps.length - 1, index))
    setStepIndex(next)
    setMinimized(false)
    persistStep(next)
  }

  const nextStep = () => {
    if (stepIndex >= onboardingSteps.length - 1) {
      finishGuide()
      return
    }
    goToStep(stepIndex + 1)
  }

  const previousStep = () => goToStep(stepIndex - 1)
  const minimize = () => setMinimized(true)
  const expand = () => setMinimized(false)

  return {
    open,
    minimized,
    stepIndex,
    step: onboardingSteps[stepIndex] ?? onboardingSteps[0]!,
    openGuide,
    closeGuide,
    finishGuide,
    goToStep,
    nextStep,
    previousStep,
    minimize,
    expand,
  }
}
