import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { describe, expect, it, vi } from 'vitest'

import { ApiError, studyApi } from '../../api/client'
import { AuthContext, type AuthState } from '../../app/auth'
import type { AuthUser } from '../../api/types'
import { authUser, problem } from '../../test/fixtures'
import { createTestQueryClient } from '../../test/render'
import { AuthPage } from './AuthPage'

function renderAuthPage({
  mode,
  initialUser = null,
  from,
  setCurrentUser = vi.fn(),
}: {
  mode: 'login' | 'register'
  initialUser?: AuthUser | null
  from?: string
  setCurrentUser?: (account: AuthUser) => void
}) {
  const queryClient = createTestQueryClient()
  const user = userEvent.setup()
  const path = mode === 'register' ? '/register' : '/login'
  const initialEntries: (string | { pathname: string; state: { from: string } })[] =
    from === undefined ? [path] : [{ pathname: path, state: { from } }]

  function Harness() {
    const [currentUser, setCurrentUserState] = useState<AuthUser | null>(initialUser)
    const authState: AuthState = {
      user: currentUser,
      loading: false,
      error: null,
      refresh: vi.fn(),
      setCurrentUser: (account) => {
        setCurrentUserState(account)
        setCurrentUser(account)
      },
      logout: vi.fn(),
    }
    return (
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={initialEntries}>
          <AuthContext.Provider value={authState}>
            <Routes>
              <Route element={<AuthPage mode={mode} />} path={path} />
              <Route element={<div>home-destination</div>} path="/" />
              <Route element={<div>admin-destination</div>} path="/admin" />
              <Route element={<div>notes-destination</div>} path="/notes" />
            </Routes>
          </AuthContext.Provider>
        </MemoryRouter>
      </QueryClientProvider>
    )
  }

  return { queryClient, user, setCurrentUser, ...render(<Harness />) }
}

describe('AuthPage', () => {
  it('shows only login fields in login mode', () => {
    renderAuthPage({ mode: 'login' })

    expect(screen.getByRole('heading', { name: '登录 Finals Desk' })).toBeInTheDocument()
    expect(screen.getByLabelText('邮箱')).toBeInTheDocument()
    expect(screen.getByLabelText('密码')).toBeInTheDocument()
    expect(screen.queryByLabelText('姓名')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('邀请码')).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: '注册账号' })).toHaveAttribute('href', '/register')
  })

  it('shows registration fields in register mode', () => {
    renderAuthPage({ mode: 'register' })

    expect(screen.getByRole('heading', { name: '开始你的复习工作区' })).toBeInTheDocument()
    expect(screen.getByLabelText('邀请码')).toBeInTheDocument()
    expect(screen.getByLabelText('姓名')).toBeInTheDocument()
    expect(screen.getByLabelText('邮箱')).toBeInTheDocument()
    expect(screen.getByLabelText('密码')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '直接登录' })).toHaveAttribute('href', '/login')
  })

  it('requires email and password and refuses an empty submit', async () => {
    const login = vi.spyOn(studyApi, 'login')
    const { user } = renderAuthPage({ mode: 'login' })

    expect(screen.getByLabelText('邮箱')).toBeRequired()
    expect(screen.getByLabelText('密码')).toBeRequired()

    await user.click(screen.getByRole('button', { name: '登录' }))

    expect(login).not.toHaveBeenCalled()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('shows the API failure message when login fails', async () => {
    vi.spyOn(studyApi, 'login').mockRejectedValue(
      new ApiError(problem({ title: '邮箱或密码不正确', detail: '邮箱或密码不正确' })),
    )
    const { user } = renderAuthPage({ mode: 'login' })

    await user.type(screen.getByLabelText('邮箱'), 'student@example.com')
    await user.type(screen.getByLabelText('密码'), 'wrong-password')
    await user.click(screen.getByRole('button', { name: '登录' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('登录未完成')
    expect(screen.getByRole('alert')).toHaveTextContent('邮箱或密码不正确')
  })

  it('shows the API failure message when registration fails', async () => {
    vi.spyOn(studyApi, 'register').mockRejectedValue(
      new ApiError(problem({ title: '邀请码无效', detail: '邀请码无效' })),
    )
    const { user } = renderAuthPage({ mode: 'register' })

    await user.type(screen.getByLabelText('姓名'), '新同学')
    await user.type(screen.getByLabelText('邮箱'), 'new@example.com')
    await user.type(screen.getByLabelText('密码'), 'correct-password')
    await user.click(screen.getByRole('button', { name: '创建账号' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('注册未完成')
    expect(screen.getByRole('alert')).toHaveTextContent('邀请码无效')
  })

  it('calls setCurrentUser with the account and opens the workspace after login', async () => {
    const account = authUser({ id: 'account-login' })
    vi.spyOn(studyApi, 'login').mockResolvedValue(account)
    const setCurrentUser = vi.fn()
    const { user } = renderAuthPage({ mode: 'login', setCurrentUser })

    await user.type(screen.getByLabelText('邮箱'), account.email)
    await user.type(screen.getByLabelText('密码'), 'correct-password')
    await user.click(screen.getByRole('button', { name: '登录' }))

    await waitFor(() => expect(setCurrentUser).toHaveBeenCalledWith(account))
    expect(await screen.findByText('home-destination')).toBeInTheDocument()
  })

  it('registers with trimmed fields and the provided invite code', async () => {
    const account = authUser({ id: 'account-register', email: 'new@example.com' })
    const register = vi.spyOn(studyApi, 'register').mockResolvedValue(account)
    const setCurrentUser = vi.fn()
    const { user } = renderAuthPage({ mode: 'register', setCurrentUser })

    await user.type(screen.getByLabelText('邀请码'), '  invite-123  ')
    await user.type(screen.getByLabelText('姓名'), '  新同学  ')
    await user.type(screen.getByLabelText('邮箱'), ' new@example.com ')
    await user.type(screen.getByLabelText('密码'), 'correct-password')
    await user.click(screen.getByRole('button', { name: '创建账号' }))

    await waitFor(() =>
      expect(register).toHaveBeenCalledWith({
        email: 'new@example.com',
        password: 'correct-password',
        display_name: '新同学',
        invite_code: 'invite-123',
      }),
    )
    await waitFor(() => expect(setCurrentUser).toHaveBeenCalledWith(account))
  })

  it('omits the invite code when registration does not provide one', async () => {
    const account = authUser({ id: 'account-register', email: 'new@example.com' })
    const register = vi.spyOn(studyApi, 'register').mockResolvedValue(account)
    const { user } = renderAuthPage({ mode: 'register' })

    await user.type(screen.getByLabelText('姓名'), '新同学')
    await user.type(screen.getByLabelText('邮箱'), 'new@example.com')
    await user.type(screen.getByLabelText('密码'), 'correct-password')
    await user.click(screen.getByRole('button', { name: '创建账号' }))

    await waitFor(() =>
      expect(register).toHaveBeenCalledWith({
        email: 'new@example.com',
        password: 'correct-password',
        display_name: '新同学',
      }),
    )
  })

  it('redirects an authenticated user away from the login page', () => {
    renderAuthPage({ mode: 'login', initialUser: authUser() })

    expect(screen.getByText('home-destination')).toBeInTheDocument()
  })

  it('sends an authenticated admin to the management console', () => {
    renderAuthPage({ mode: 'login', initialUser: authUser({ role: 'admin' }) })

    expect(screen.getByText('admin-destination')).toBeInTheDocument()
  })

  it('returns a user to their originally requested route', () => {
    renderAuthPage({ mode: 'login', initialUser: authUser(), from: '/notes' })

    expect(screen.getByText('notes-destination')).toBeInTheDocument()
  })

  it('sends a user who requested an admin route home instead', () => {
    renderAuthPage({ mode: 'login', initialUser: authUser(), from: '/admin' })

    expect(screen.getByText('home-destination')).toBeInTheDocument()
  })
})
