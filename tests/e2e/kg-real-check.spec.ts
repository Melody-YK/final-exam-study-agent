import { expect, test } from '@playwright/test'

import { installMockApi } from './mockApi'

// Simulates the real acceptance corpus scale — 12 documents and 69 ranked concepts. The new
// default is the full graph; the core budget remains available as an explicit fallback view.
test('realistic corpus opens complete and can switch back to the core concept budget', async ({ page }) => {
  await installMockApi(page, { knowledgeGraphScale: 'large' })
  await page.goto('/graph')
  await expect(page.getByRole('heading', { name: '课程概念地图' })).toBeVisible()
  await expect(page.getByLabel('课程概念地图画布')).toBeVisible()

  await expect(page.getByText('12 份资料 · 69 个高频概念')).toBeVisible()
  await expect(page.getByText('已聚焦核心概念')).toHaveCount(0)
  await expect(page.locator('.knowledge-node--concept')).toHaveCount(69)
  await expect(page.locator('.knowledge-node--concept').filter({ hasText: '概念69' })).toBeVisible()

  await page.getByRole('button', { name: '只看核心概念' }).click()

  await expect(page.getByText('12 份资料 · 35 个高频概念')).toBeVisible()
  await expect(page.getByText('已聚焦核心概念')).toBeVisible()
  await expect(page.locator('.knowledge-node--concept')).toHaveCount(35)
  await expect(page.locator('.knowledge-node--concept').filter({ hasText: '概念36' })).toHaveCount(0)

  await page.getByRole('button', { name: '显示更多' }).click()

  await expect(page.getByText('12 份资料 · 69 个高频概念')).toBeVisible()
  await expect(page.locator('.knowledge-node--concept')).toHaveCount(69)
})
