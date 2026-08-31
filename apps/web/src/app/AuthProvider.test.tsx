import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'

import { studyApi } from '../api/client'
import type { AuthUser } from '../api/types'
import { authUser } from '../test/fixtures'
import { createTestQueryClient } from '../test/render'
import { AUTH_QUERY_KEY, useAuth } from './auth'
import { AuthProvider } from './AuthProvider'

function AuthProbe() {
  const auth = useAuth()
  return (
    <div>
      <output data-testid="user">{auth.user ? auth.user.email : 'none'}</output>
      <output data-testid="loading">{String(auth.loading)}</output>
      <output data-testid="error">{auth.error instanceof Error ? auth.error.message : 'none'}</output>
      <button onClick={() => auth.setCurrentUser(authUser())} type="button">
        写入当前用户
      </button>
      <button onClick={() => void auth.logout()} type="button">
        退出登录
      </button>
    </div>
  )
}

function renderAuthProvider(ui: ReactNode) {
  const queryClient = createTestQueryClient()
  const user = userEvent.setup()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  return {
    queryClient,
    user,
    ...render(<AuthProvider>{ui}</AuthProvider>, { wrapper }),
  }
}

describe('AuthProvider', () => {
  it('reports loading while the current user request is in flight', () => {
    vi.spyOn(studyApi, 'currentUser').mockReturnValue(new Promise<AuthUser | null>(() => undefined))

    renderAuthProvider(<AuthProbe />)

    expect(screen.getByTestId('loading')).toHaveTextContent('true')
    expect(screen.getByTestId('user')).toHaveTextContent('none')
  })

  it('exposes the current user once the request succeeds', async () => {
    vi.spyOn(studyApi, 'currentUser').mockResolvedValue(authUser({ email: 'student@example.com' }))

    renderAuthProvider(<AuthProbe />)

    await waitFor(() => expect(screen.getByTestId('user')).toHaveTextContent('student@example.com'))
    expect(screen.getByTestId('loading')).toHaveTextContent('false')
    expect(screen.getByTestId('error')).toHaveTextContent('none')
  })

  it('exposes the failed request state without a user', async () => {
    vi.spyOn(studyApi, 'currentUser').mockRejectedValue(new Error('auth unavailable'))

    renderAuthProvider(<AuthProbe />)

    await waitFor(() => expect(screen.getByTestId('error')).toHaveTextContent('auth unavailable'))
    expect(screen.getByTestId('user')).toHaveTextContent('none')
    expect(screen.getByTestId('loading')).toHaveTextContent('false')
  })

  it('writes the auth cache when setCurrentUser is called without refetching', async () => {
    vi.spyOn(studyApi, 'currentUser').mockResolvedValue(null)
    const { queryClient, user } = renderAuthProvider(<AuthProbe />)

    await user.click(screen.getByRole('button', { name: '写入当前用户' }))

    await waitFor(() => expect(screen.getByTestId('user')).toHaveTextContent('student@example.com'))
    expect(queryClient.getQueryData(AUTH_QUERY_KEY)).toEqual(authUser())
    expect(studyApi.currentUser).toHaveBeenCalledOnce()
  })

  it('logs out: calls the API, removes non-auth queries, and clears the auth query', async () => {
    vi.spyOn(studyApi, 'currentUser').mockResolvedValue(authUser())
    const logout = vi.spyOn(studyApi, 'logout').mockResolvedValue()
    const { queryClient, user } = renderAuthProvider(<AuthProbe />)
    await screen.findByTestId('user')

    queryClient.setQueryData(['courses'], [{ id: 'course-1' }])
    expect(queryClient.getQueryData(['courses'])).toBeDefined()

    await user.click(screen.getByRole('button', { name: '退出登录' }))

    await waitFor(() => expect(screen.getByTestId('user')).toHaveTextContent('none'))
    expect(logout).toHaveBeenCalledOnce()
    expect(queryClient.getQueryData(['courses'])).toBeUndefined()
    expect(queryClient.getQueryData(AUTH_QUERY_KEY)).toBeNull()
  })
})
