import { createPortal } from 'react-dom'
import { BookOpen, FileSearch, GraduationCap, Library, Map as MapIcon, MessageSquareText, Network } from 'lucide-react'
import { useSyncExternalStore } from 'react'
import { NavLink, useLocation } from 'react-router'

import { useWorkspace } from './WorkspaceContext'
import { LearningPage } from '../features/learning/LearningPage'

const desktopDestinations = [
  { to: '/', label: '资料', icon: Library, end: true, onboardingTarget: 'library' },
  { to: '/qa', label: '问答', icon: MessageSquareText, end: false, onboardingTarget: 'qa' },
  { to: '/notes', label: '笔记', icon: BookOpen, end: false, onboardingTarget: 'notes' },
  { to: '/learning', label: '练习', icon: GraduationCap, end: false, onboardingTarget: 'learning' },
  { to: '/graph', label: '概念地图', icon: Network, end: false, onboardingTarget: 'graph' },
  { to: '/semantic-map', label: '语义地图', icon: MapIcon, end: false },
] as const

// The mobile bottom bar stays at five destinations; the semantic map lives in
// the Library's study actions there, so the bar is shared with desktop minus
// the sixth entry.
const mobileDestinations = desktopDestinations.filter(({ to }) => to !== '/semantic-map')

interface WorkspaceNavigationProps {
  mobile?: boolean
}

function subscribeToWorkspaceContent(onChange: () => void): () => void {
  if (typeof MutationObserver === 'undefined' || document.body === null) return () => undefined
  const observer = new MutationObserver(onChange)
  observer.observe(document.body, { childList: true, subtree: true })
  return () => observer.disconnect()
}

function getWorkspaceContent(): HTMLElement | null {
  return document.getElementById('workspace-content')
}

function LearningPagePortal() {
  const target = useSyncExternalStore(subscribeToWorkspaceContent, getWorkspaceContent, () => null)

  return target === null ? null : createPortal(<LearningPage />, target)
}

export function WorkspaceNavigation({ mobile = false }: WorkspaceNavigationProps) {
  const location = useLocation()
  const { hasUnsavedChanges } = useWorkspace()
  const destinations = mobile ? mobileDestinations : desktopDestinations

  return (
    <nav aria-label={mobile ? '移动学习视图' : '学习视图'} className={mobile ? 'mobile-nav' : 'workspace-nav'}>
      {!mobile ? (
        <div className="workspace-nav__label">
          <FileSearch aria-hidden="true" size={15} />
          <span>学习工作区</span>
        </div>
      ) : null}
      {destinations.map(({ to, label, icon: Icon, end, ...destination }) => (
        <NavLink
          data-onboarding-target={
            'onboardingTarget' in destination ? destination.onboardingTarget : undefined
          }
          end={end}
          key={to}
          onClick={(event) => {
            if (
              !hasUnsavedChanges ||
              location.pathname === to ||
              event.button !== 0 ||
              event.metaKey ||
              event.ctrlKey ||
              event.shiftKey ||
              event.altKey
            ) {
              return
            }
            if (!window.confirm('当前有未保存的笔记修改，确定离开吗？')) {
              event.preventDefault()
            }
          }}
          to={to}
        >
          <Icon aria-hidden="true" size={mobile ? 20 : 18} strokeWidth={1.8} />
          <span>{label}</span>
        </NavLink>
      ))}
      {!mobile && location.pathname === '/learning' ? <LearningPagePortal /> : null}
    </nav>
  )
}
