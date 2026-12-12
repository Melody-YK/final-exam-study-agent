import { useState } from 'react'

import { applyTheme, initTheme, storeTheme, THEME_OPTIONS, type ThemeName } from './theme'
import '../styles/theme-switcher.css'

/**
 * Development-only style switcher.
 *
 * Lets the four token themes be compared on a live workspace without editing
 * code. Excluded from production builds by the caller.
 */
export function ThemeSwitcher() {
  const [theme, setTheme] = useState<ThemeName>(() => initTheme())

  const select = (next: ThemeName) => {
    applyTheme(next)
    storeTheme(next)
    setTheme(next)
  }

  return (
    <div className="theme-switcher" role="group" aria-label="界面风格">
      <span className="theme-switcher__label">风格</span>
      {THEME_OPTIONS.map((option) => (
        <button
          aria-pressed={theme === option.name}
          className="theme-switcher__option"
          key={option.name}
          onClick={() => select(option.name)}
          type="button"
        >
          {option.label}
        </button>
      ))}
    </div>
  )
}
