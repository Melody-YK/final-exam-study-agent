import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router'
import { describe, expect, it, vi } from 'vitest'

import { studyApi } from '../api/client'
import { authUser, noteRecord } from '../test/fixtures'
import { availableCapabilities, createTestQueryClient } from '../test/render'
import { AuthContext } from './auth'
import { WorkspaceShell } from './WorkspaceShell'

function LocationProbe() {
  const location = useLocation()
  return <output data-testid="workspace-path">{location.pathname}</output>
}

async function renderUnsavedNotes() {
  vi.spyOn(studyApi, 'getCourse').mockResolvedValue({
    id: 'course-1',
    title: '操作系统',
    lifecycle: 'active',
  })
  vi.spyOn(studyApi, 'capabilities').mockResolvedValue(availableCapabilities)
  vi.spyOn(studyApi, 'listNotes').mockResolvedValue([noteRecord()])
  vi.spyOn(studyApi, 'listDocuments').mockResolvedValue([])
  vi.spyOn(studyApi, 'subscribe').mockReturnValue(vi.fn())
  const user = userEvent.setup()
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <MemoryRouter initialEntries={['/notes']}>
        <AuthContext.Provider
          value={{
            user: authUser(),
            loading: false,
            error: null,
            refresh: vi.fn(),
            setCurrentUser: vi.fn(),
            logout: vi.fn(),
          }}
        >
          <WorkspaceShell courseId="course-1" onLeaveCourse={vi.fn()} />
          <LocationProbe />
        </AuthContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  await screen.findByLabelText('笔记阅读视图')
  await user.click(screen.getByRole('button', { name: '编辑' }))
  await user.clear(screen.getByLabelText('笔记正文'))
  await user.type(screen.getByLabelText('笔记正文'), '需要保留的笔记草稿')
  return user
}

describe('WorkspaceShell onboarding navigation', () => {
  it.each([false, true])('confirms leaving an unsaved note (discard=%s)', async (discard) => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(discard)
    const user = await renderUnsavedNotes()

    await user.click(screen.getByRole('button', { name: '从资料开始' }))

    expect(confirm).toHaveBeenCalledWith('当前有未保存的笔记修改，确定离开吗？')
    expect(screen.getByTestId('workspace-path')).toHaveTextContent(discard ? /^\/$/ : '/notes')
    if (!discard) expect(screen.getByLabelText('笔记正文')).toHaveValue('需要保留的笔记草稿')
  })

  it('keeps a draft without prompting when the guide targets the current page', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    const user = await renderUnsavedNotes()

    await user.click(screen.getByRole('button', { name: '第 4 步：笔记：先选风格，再生成' }))
    await user.click(screen.getByRole('button', { name: '去生成笔记' }))

    expect(confirm).not.toHaveBeenCalled()
    expect(screen.getByTestId('workspace-path')).toHaveTextContent('/notes')
    expect(screen.getByLabelText('笔记正文')).toHaveValue('需要保留的笔记草稿')
  })
})
