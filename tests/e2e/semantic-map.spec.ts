import { expect, test, type Page } from '@playwright/test'

import { installMockApi } from './mockApi'

const browserErrors = new WeakMap<Page, { pageErrors: string[]; consoleErrors: string[] }>()

async function expectRendererReady(page: Page) {
  const canvas = page.getByLabel('语义地图画布')
  await expect(canvas).toHaveAttribute('data-renderer-ready', 'true')
  await expect(canvas.locator('.semantic-map-loading')).toHaveCount(0)
  await expect(canvas.locator('canvas')).toBeVisible()
}

test.beforeEach(async ({ page }) => {
  const pageErrors: string[] = []
  const consoleErrors: string[] = []
  browserErrors.set(page, { pageErrors, consoleErrors })
  page.on('pageerror', (error) => pageErrors.push(error.message))
  page.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  await installMockApi(page)
  await page.goto('/')
})

test.afterEach(async ({ page }) => {
  const errors = browserErrors.get(page)
  expect(errors?.pageErrors ?? []).toEqual([])
  expect(errors?.consoleErrors ?? []).toEqual([])
})

test('semantic map opens from the library and renders its course-scoped projection', async ({
  page,
}) => {
  await page
    .getByRole('region', { name: '学习就绪入口' })
    .getByRole('link', { name: '查看语义地图' })
    .click()

  await expect(page).toHaveURL(/\/semantic-map$/)
  await expect(page.getByRole('heading', { name: '课程语义地图' })).toBeVisible()
  await expect(page.getByText('3 个内容块 · 2 份资料')).toBeVisible()
  await expect(page.getByRole('list', { name: '资料颜色图例' })).toContainText('调度算法.md')
  await expect(page.getByRole('list', { name: '资料颜色图例' })).toContainText('进程与线程.pdf')
  await expectRendererReady(page)
})

test('semantic map searches, filters, selects a result, and opens its source', async ({ page }) => {
  await page.getByRole('link', { name: '查看语义地图' }).click()
  await expectRendererReady(page)

  await page.getByLabel('搜索内容块').fill('进程')
  await page.getByRole('button', { name: '搜索', exact: true }).click()
  const results = page.getByRole('region', { name: '搜索结果' })
  await expect(results).toContainText('1 个匹配')
  await expect(results.getByRole('button', { name: /调度算法\.md.*第 2 页/ })).toBeVisible()

  const legend = page.getByRole('list', { name: '资料颜色图例' })
  await legend.getByRole('button', { name: '调度算法.md' }).click()
  await expect(legend.getByRole('button', { name: '调度算法.md' })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
  await expect(page.getByText('2 / 3 个内容块')).toBeVisible()

  await results.getByRole('button', { name: /调度算法\.md.*第 2 页/ }).click()
  const details = page.getByRole('complementary', { name: '语义点详情' })
  await expect(details.getByRole('heading', { name: '调度算法.md' })).toBeVisible()
  await details.getByRole('button', { name: '查看原文' }).click()
  const source = page.getByRole('dialog', { name: '来源' })
  await expect(source).toContainText('进程是资源分配的基本单位')
  await expect(source.getByRole('article', { name: 'Markdown 章节：进程调度' })).toBeVisible()
})

test('QA deep link loads an overlay and retains it after URL cleanup', async ({ page }) => {
  await page.goto('/qa')
  await page.getByLabel('课程问题').fill('什么是进程？')
  await page.getByRole('button', { name: '提交问题' }).click()
  await expect(page.getByText('已有课程来源')).toBeVisible()
  await page.getByRole('link', { name: '在语义地图中查看' }).click()

  await expect(page).toHaveURL(/\/semantic-map$/)
  await expectRendererReady(page)
  const overlay = page.getByRole('region', { name: '问答落点' })
  await expect(overlay).toContainText('1 个候选')
  await expect(overlay).toContainText('来自 1 轮检索')
})
