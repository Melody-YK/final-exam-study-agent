import { expect, test, type Page, type TestInfo } from '@playwright/test'

import { installMockApi } from './mockApi'
import { verifyView } from './visualChecks'

async function verifyMobileLibraryClearance(page: Page, testInfo: TestInfo) {
  const clearance = await page.evaluate(async () => {
    const nav = document.querySelector<HTMLElement>('.mobile-nav')
    if (!nav || getComputedStyle(nav).display === 'none') return null
    window.scrollTo(0, document.documentElement.scrollHeight)
    await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()))
    const lastAction = document.querySelector<HTMLElement>(
      '.document-table tbody tr:last-child .table-actions button:last-child',
    )
    return lastAction
      ? { actionBottom: lastAction.getBoundingClientRect().bottom, navTop: nav.getBoundingClientRect().top }
      : null
  })
  if (clearance) {
    expect(clearance.actionBottom, 'last Library action should clear the fixed mobile nav').toBeLessThanOrEqual(
      clearance.navTop + 1,
    )
    const pixels = await page.screenshot({ path: testInfo.outputPath('library-bottom.png') })
    expect(pixels.byteLength, 'Library bottom screenshot should be nonblank').toBeGreaterThan(10_000)
    await page.evaluate(() => window.scrollTo(0, 0))
  }
}

test('primary views stay nonblank and free of overflow or control overlap', async ({ page }, testInfo) => {
  await installMockApi(page)
  await page.goto('/')
  await expect(page.getByRole('heading', { name: '课程资料' })).toBeVisible()
  await verifyView(page, testInfo, 'library')
  await verifyMobileLibraryClearance(page, testInfo)

  await page.getByRole('link', { name: '问答', exact: true }).click()
  await page.getByLabel('课程问题').fill('什么是进程？')
  await page.getByRole('button', { name: '提交问题' }).click()
  await expect(page.getByText('已有课程来源')).toBeVisible()
  await verifyView(page, testInfo, 'qa')

  await page.getByRole('button', { name: /进程页面\.png/ }).click()
  await expect(page.getByRole('img', { name: '进程页面.png 第 6 页' })).toBeVisible()
  await verifyView(page, testInfo, 'source')
  await page.getByRole('button', { name: '关闭' }).click()

  await page.getByRole('link', { name: '笔记' }).click()
  await expect(page.getByLabel('笔记阅读视图')).toBeVisible()
  await verifyView(page, testInfo, 'notes')
  await page.getByRole('button', { name: '进入沉浸模式' }).click()
  await expect(page.locator('.app-shell')).toHaveClass(/app-shell--immersive-notes/)
  await expect(page.locator('.topbar')).toBeHidden()
  await expect(page.locator('.workspace-sidebar')).toBeHidden()
  await expect(page.locator('.mobile-nav')).toBeHidden()
  await verifyView(page, testInfo, 'notes-immersive')
  await page.getByRole('button', { name: '编辑' }).click()
  await expect(page.getByLabel('笔记正文')).toBeVisible()
  await page.getByRole('button', { name: '阅读' }).click()
  await expect(page.getByLabel('笔记阅读视图')).toBeVisible()
  await page.getByRole('button', { name: '退出沉浸模式' }).click()
  await expect(page.locator('.app-shell')).not.toHaveClass(/app-shell--immersive-notes/)
  const noteLayout = await page.evaluate(() => {
    const pageRoot = document.querySelector<HTMLElement>('.page--notes')
    const preview = document.querySelector<HTMLElement>('.note-preview')
    if (!pageRoot || !preview) return null
    const paragraphs = document.createDocumentFragment()
    for (let index = 0; index < 80; index += 1) {
      const paragraph = document.createElement('p')
      paragraph.textContent = `滚动测试正文 ${index + 1}`
      paragraphs.append(paragraph)
    }
    preview.append(paragraphs)
    return {
      pageOverflowY: getComputedStyle(pageRoot).overflowY,
      previewOverflowY: getComputedStyle(preview).overflowY,
      previewScrolls: preview.scrollHeight > preview.clientHeight,
      rootHeight: document.documentElement.scrollHeight,
      viewportHeight: window.innerHeight,
    }
  })
  expect(noteLayout).not.toBeNull()
  expect(noteLayout?.pageOverflowY).toBe('hidden')
  expect(noteLayout?.previewOverflowY).toBe('auto')
  expect(noteLayout?.previewScrolls).toBe(true)
  expect(noteLayout?.rootHeight).toBeLessThanOrEqual((noteLayout?.viewportHeight ?? 0) + 1)
  await page.getByRole('button', { name: '切换到正文目录' }).click()
  await expect(page.getByRole('navigation', { name: '正文目录' })).toBeVisible()
  await page.getByRole('button', { name: '切换到笔记列表' }).click()
  await expect(page.getByLabel('切换笔记')).toBeVisible()

  await page.getByRole('link', { name: '概念地图' }).click()
  await expect(page.getByRole('heading', { name: '课程概念地图' })).toBeVisible()
  await verifyView(page, testInfo, 'concept-map')

  await page.getByRole('link', { name: '资料' }).click()
  await page.getByRole('button', { name: '删除资料' }).first().click()
  await expect(page.getByRole('dialog', { name: /删除/ })).toBeVisible()
  await verifyView(page, testInfo, 'delete-dialog')
})
