export const THEMES = ['verdant', 'indigo', 'midnight', 'paper'] as const

export type ThemeName = (typeof THEMES)[number]

export interface ThemeOption {
  name: ThemeName
  label: string
}

export const THEME_OPTIONS: readonly ThemeOption[] = [
  { name: 'verdant', label: '原生绿' },
  { name: 'indigo', label: '现代靛蓝' },
  { name: 'midnight', label: '深夜暗色' },
  { name: 'paper', label: '书卷学术' },
]

export const DEFAULT_THEME: ThemeName = 'verdant'

const STORAGE_KEY = 'study-agent.theme'

function isThemeName(value: string | null): value is ThemeName {
  return value !== null && (THEMES as readonly string[]).includes(value)
}

export function readStoredTheme(): ThemeName | null {
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY)
    return isThemeName(stored) ? stored : null
  } catch {
    return null
  }
}

/** Applies a theme by setting `data-theme` on the document root. */
export function applyTheme(theme: ThemeName): void {
  document.documentElement.dataset.theme = theme
}

export function storeTheme(theme: ThemeName): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, theme)
  } catch {
    // Storage can be unavailable (private mode); the theme still applies for this session.
  }
}

/**
 * Resolves the persisted theme (falling back to the default) and applies it.
 * Called before the first render so the workspace never flashes the wrong palette.
 */
export function initTheme(): ThemeName {
  const theme = readStoredTheme() ?? DEFAULT_THEME
  applyTheme(theme)
  return theme
}
