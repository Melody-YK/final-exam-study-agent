import { QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'

import { ApiError, studyApi } from '../api/client'
import type { Course } from '../api/types'
import { authUser, course, problem } from '../test/fixtures'
import { createTestQueryClient } from '../test/render'
import { CourseSetup } from './CourseSetup'

function renderCourseSetup() {
  const queryClient = createTestQueryClient()
  const user = userEvent.setup()
  const onSelected = vi.fn<(courseId: string) => void>()
  const onSignOut = vi.fn<() => Promise<void>>()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  return {
    queryClient,
    user,
    onSelected,
    onSignOut,
    ...render(<CourseSetup account={authUser()} onSelected={onSelected} onSignOut={onSignOut} />, { wrapper }),
  }
}

describe('CourseSetup', () => {
  it('shows the account identity and a loading state while courses load', () => {
    vi.spyOn(studyApi, 'listCourses').mockReturnValue(new Promise<Course[]>(() => undefined))

    renderCourseSetup()

    expect(screen.getByText('复习同学')).toBeInTheDocument()
    expect(screen.getByText('student@example.com')).toBeInTheDocument()
    expect(screen.getByText('读取课程')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('renders the API error and retries the course list', async () => {
    const listCourses = vi
      .spyOn(studyApi, 'listCourses')
      .mockRejectedValueOnce(new ApiError(problem({ title: '数据库未就绪' })))
      .mockResolvedValueOnce([course({ id: 'course-2', title: '数据结构' })])
    const { user } = renderCourseSetup()

    expect(await screen.findByRole('alert')).toHaveTextContent('无法读取课程')

    await user.click(screen.getByRole('button', { name: '重试' }))

    expect(await screen.findByRole('button', { name: /数据结构/ })).toBeInTheDocument()
    expect(listCourses).toHaveBeenCalledTimes(2)
  })

  it('shows the empty state when no courses exist yet', async () => {
    vi.spyOn(studyApi, 'listCourses').mockResolvedValue([])

    renderCourseSetup()

    expect(await screen.findByText('还没有课程，从下面创建一个工作区。')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: '第一次使用说明' })).toHaveTextContent('第一次使用 Finals Desk')
    expect(screen.getByText('上传并等索引')).toBeInTheDocument()
  })

  it('selects an existing course from the list', async () => {
    vi.spyOn(studyApi, 'listCourses').mockResolvedValue([course()])
    const { onSelected, user } = renderCourseSetup()

    await user.click(await screen.findByRole('button', { name: /操作系统/ }))

    expect(onSelected).toHaveBeenCalledWith('course-1')
  })

  it('disables submission while the title is whitespace only', async () => {
    vi.spyOn(studyApi, 'listCourses').mockResolvedValue([])
    const { user } = renderCourseSetup()

    await user.type(screen.getByLabelText('课程名称'), '   ')

    expect(screen.getByRole('button', { name: '创建课程' })).toBeDisabled()
  })

  it('submits the trimmed title and reports the created course', async () => {
    const createCourse = vi
      .spyOn(studyApi, 'createCourse')
      .mockResolvedValue(course({ id: 'course-new', title: '操作系统' }))
    vi.spyOn(studyApi, 'listCourses').mockResolvedValue([])
    const { onSelected, user } = renderCourseSetup()

    await user.type(screen.getByLabelText('课程名称'), '  操作系统  ')
    await user.click(screen.getByRole('button', { name: '创建课程' }))

    await waitFor(() => expect(createCourse).toHaveBeenCalledWith('操作系统'))
    await waitFor(() => expect(onSelected).toHaveBeenCalledWith('course-new'))
  })

  it('renders the API problem title when course creation fails', async () => {
    vi.spyOn(studyApi, 'listCourses').mockResolvedValue([])
    vi.spyOn(studyApi, 'createCourse').mockRejectedValue(new ApiError(problem({ title: '课程标题已被使用' })))
    const { user } = renderCourseSetup()

    await user.type(screen.getByLabelText('课程名称'), '操作系统')
    await user.click(screen.getByRole('button', { name: '创建课程' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('课程标题已被使用')
  })

  it('falls back to a friendly message for non-API creation failures', async () => {
    vi.spyOn(studyApi, 'listCourses').mockResolvedValue([])
    vi.spyOn(studyApi, 'createCourse').mockRejectedValue(new Error('network down'))
    const { user } = renderCourseSetup()

    await user.type(screen.getByLabelText('课程名称'), '操作系统')
    await user.click(screen.getByRole('button', { name: '创建课程' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('无法创建课程，请检查本地 API。')
  })

  it('calls the sign-out callback', async () => {
    vi.spyOn(studyApi, 'listCourses').mockResolvedValue([])
    const { onSignOut, user } = renderCourseSetup()

    await user.click(screen.getByRole('button', { name: '退出登录' }))

    await waitFor(() => expect(onSignOut).toHaveBeenCalledOnce())
  })
})
