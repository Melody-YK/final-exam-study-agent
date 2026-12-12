import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import { App } from './app/App'
import { initTheme } from './app/theme'
import './styles/tokens.css'
import './styles/base.css'
import './styles/auth-admin.css'
import './styles/workspace.css'
import './styles/responsive.css'
import './styles/onboarding.css'

const root = document.getElementById('root')

if (root === null) {
  throw new Error('Missing #root application mount point')
}

initTheme()

createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
