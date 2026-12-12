import { afterEach, describe, expect, it } from 'vitest'

import { applyTheme, DEFAULT_THEME, initTheme, readStoredTheme, storeTheme, THEMES } from './theme'

afterEach(() => {
  window.localStorage.clear()
  delete document.documentElement.dataset.theme
})

describe('theme', () => {
  it('exposes the four selectable themes with a default among them', () => {
    expect(THEMES).toHaveLength(4)
    expect(THEMES).toContain(DEFAULT_THEME)
  })

  it('applies the theme to the document root', () => {
    applyTheme('midnight')
    expect(document.documentElement.dataset.theme).toBe('midnight')
  })

  it('round-trips a stored theme', () => {
    storeTheme('paper')
    expect(readStoredTheme()).toBe('paper')
  })

  it('ignores an unknown stored value', () => {
    window.localStorage.setItem('study-agent.theme', 'chartreuse')
    expect(readStoredTheme()).toBeNull()
  })

  it('falls back to the default when nothing is stored', () => {
    expect(initTheme()).toBe(DEFAULT_THEME)
    expect(document.documentElement.dataset.theme).toBe(DEFAULT_THEME)
  })

  it('restores the persisted theme on init', () => {
    storeTheme('indigo')
    expect(initTheme()).toBe('indigo')
    expect(document.documentElement.dataset.theme).toBe('indigo')
  })
})
