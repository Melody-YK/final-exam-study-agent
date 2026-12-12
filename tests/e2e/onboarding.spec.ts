import { expect, test } from '@playwright/test'

import { installMockApi } from './mockApi'

test('first-run guide walks through the workflow, persists completion, and can reopen', async ({
  page,
}, testInfo) => {
  await installMockApi(page, { onboarding: true })
  await page.goto('/')

  const guide = page.getByRole('region', { name: '这个工作区不是聊天框' })
  await expect(guide).toBeVisible()
  await expect(guide.getByText('1 / 6')).toBeVisible()
  await expect(
    page.locator('[data-onboarding-target="library"]').first(),
  ).toHaveClass(/is-onboarding-target/)
  const pixels = await page.screenshot({
    path: testInfo.outputPath('onboarding-guide.png'),
  })
  expect(pixels.byteLength).toBeGreaterThan(10_000)

  await guide.getByRole('button', { name: '下一步' }).click()
  await expect(
    page.getByRole('region', { name: '资料：先让课件进来' }),
  ).toBeVisible()

  await page.getByRole('button', { name: '去上传资料' }).click()
  const dock = page.getByRole('button', { name: '继续新手引导' })
  await expect(dock).toBeVisible()
  await expect(page).toHaveURL(/\/$/)

  await dock.click()
  const libraryGuide = page.getByRole('region', { name: '资料：先让课件进来' })
  await expect(libraryGuide).toBeVisible()
  await libraryGuide
    .getByRole('button', { name: '第 6 步：练习：把不会的变成题' })
    .click()

  const finalGuide = page.getByRole('region', { name: '练习：把不会的变成题' })
  await expect(finalGuide).toBeVisible()
  await finalGuide.getByRole('button', { name: '完成引导' }).click()
  await expect(page.getByRole('region', { name: '练习：把不会的变成题' })).toHaveCount(0)

  await page.reload()
  await expect(page.getByRole('region', { name: '这个工作区不是聊天框' })).toHaveCount(0)

  await page.getByRole('button', { name: '使用指引' }).click()
  await expect(
    page.getByRole('region', { name: '这个工作区不是聊天框' }),
  ).toBeVisible()
})

test('an unfinished guide resumes at the saved step after reload', async ({ page }) => {
  await installMockApi(page, { onboarding: true })
  await page.goto('/')

  const guide = page.getByRole('region', { name: '这个工作区不是聊天框' })
  await guide.getByRole('button', { name: '下一步' }).click()
  await expect(
    page.getByRole('region', { name: '资料：先让课件进来' }),
  ).toBeVisible()

  await page.reload()

  await expect(
    page.getByRole('region', { name: '资料：先让课件进来' }),
  ).toBeVisible()
})

test('onboarding stays within a 320px viewport', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 })
  await installMockApi(page, { onboarding: true })
  await page.goto('/')

  await expect(
    page.getByRole('region', { name: '这个工作区不是聊天框' }),
  ).toBeVisible()
  const layout = await page.evaluate(() => ({
    bodyWidth: document.body.scrollWidth,
    viewport: window.innerWidth,
  }))
  expect(layout.bodyWidth).toBeLessThanOrEqual(layout.viewport)
})

test('new users see a short setup guide before creating a course', async ({
  page,
}, testInfo) => {
  await installMockApi(page, {
    emptyCourses: true,
    onboarding: true,
    seedCourseSelection: false,
  })
  await page.goto('/')

  const setupGuide = page.getByRole('region', { name: '第一次使用说明' })
  await expect(setupGuide).toBeVisible()
  await expect(setupGuide.getByText('第一次使用 Finals Desk')).toBeVisible()
  await expect(setupGuide.getByText('上传并等索引')).toBeVisible()
  await expect(page.getByLabel('课程名称')).toBeVisible()
  const pixels = await page.screenshot({
    path: testInfo.outputPath('course-setup-guide.png'),
  })
  expect(pixels.byteLength).toBeGreaterThan(10_000)
})
