import { describe, expect, it } from 'vitest'

import {
  loadOnboarding,
  onboardingIsComplete,
  onboardingStorageKey,
  saveOnboarding,
} from './onboarding'

describe('onboarding storage', () => {
  it('stores completion and the current step per account', () => {
    saveOnboarding('account-1', 3, false)
    saveOnboarding('account-2', 5, true)

    expect(onboardingStorageKey('account-1')).toBe(
      'study-agent.onboarding.v1:account-1',
    )
    expect(loadOnboarding('account-1')).toMatchObject({
      version: 1,
      completed: false,
      step: 3,
    })
    expect(onboardingIsComplete('account-1')).toBe(false)
    expect(onboardingIsComplete('account-2')).toBe(true)
  })

  it('clamps out-of-range steps and ignores corrupt records', () => {
    saveOnboarding('account-1', 99, false)
    expect(loadOnboarding('account-1')?.step).toBe(5)

    localStorage.setItem(onboardingStorageKey('account-1'), '{broken')
    expect(loadOnboarding('account-1')).toBeNull()

    localStorage.setItem(
      onboardingStorageKey('account-1'),
      JSON.stringify({ version: 9, completed: true, step: 1 }),
    )
    expect(loadOnboarding('account-1')).toBeNull()
  })
})
