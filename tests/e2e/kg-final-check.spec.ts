import { expect, test } from '@playwright/test'

import { installMockApi } from './mockApi'
import { verifyView } from './visualChecks'

test.describe('concept map final acceptance', () => {
  test.beforeEach(async ({ page }) => {
    await installMockApi(page)
    await page.goto('/graph')
    await expect(page.getByRole('heading', { name: '课程概念地图' })).toBeVisible()
    await expect(page.getByLabel('课程概念地图画布')).toBeVisible()
  })

  test('starts with the expanded graph and folds back to the core concepts', async ({ page }) => {
    const conceptNodes = page.locator('.knowledge-node--concept')
    await expect(page.getByText('2 份资料 · 5 个高频概念')).toBeVisible()
    await expect(conceptNodes).toHaveCount(5)
    await expect(conceptNodes.filter({ hasText: '线程' })).toBeVisible()
    await expect(page.getByText('已聚焦核心概念')).toHaveCount(0)
    await expect(page.getByRole('button', { name: '只看核心概念' })).toBeVisible()

    await page.getByRole('button', { name: '只看核心概念' }).click()

    await expect(page.getByText('2 份资料 · 2 个高频概念')).toBeVisible()
    await expect(conceptNodes).toHaveCount(2)
    await expect(conceptNodes.filter({ hasText: '线程' })).toHaveCount(0)
    await expect(page.getByText('已聚焦核心概念')).toBeVisible()

    await page.getByRole('button', { name: '显示更多' }).click()

    await expect(page.getByText('2 份资料 · 5 个高频概念')).toBeVisible()
    await expect(conceptNodes).toHaveCount(5)
    await expect(page.getByText('已聚焦核心概念')).toHaveCount(0)
  })

  test('dims unrelated nodes instead of hiding them and restores them on demand', async ({ page }) => {
    await page.getByRole('button', { name: '全部节点' }).click()
    await page.locator('.knowledge-node--concept').filter({ hasText: '进程' }).click()

    await expect(page.locator('.knowledge-node--course')).toHaveClass(/is-dimmed/)
    await expect(page.locator('.knowledge-node--concept').filter({ hasText: '调度' })).toHaveClass(/is-related/)
    await expect(page.locator('.knowledge-node--concept')).toHaveCount(5)

    await page.getByRole('button', { name: '全览' }).click()

    await expect(page.locator('.knowledge-node--course')).not.toHaveClass(/is-dimmed/)
  })

  test('collapses both floating panels and restores them', async ({ page }) => {
    await page.getByRole('button', { name: '隐藏控制面板' }).click()
    await expect(page.getByLabel('概念地图控制')).toHaveCount(0)
    await page.getByRole('button', { name: '显示控制面板' }).click()
    await expect(page.getByLabel('概念地图控制')).toBeVisible()

    await page.getByRole('button', { name: '收起节点详情' }).click()
    await expect(page.getByLabel('节点详情', { exact: true })).toHaveCount(0)
    await page.getByRole('button', { name: '显示节点详情' }).click()
    await expect(page.getByLabel('节点详情', { exact: true })).toBeVisible()
  })

  test('opens the dictionary entry, keeps the selection, and returns to the graph', async ({
    page,
  }, testInfo) => {
    await page.locator('.knowledge-node--concept').filter({ hasText: '进程' }).click()
    await page
      .getByRole('complementary', { name: '节点详情' })
      .getByRole('button', { name: '打开完整词典条目' })
      .click()

    const dictionary = page.getByLabel('课程本体词典工作区')
    await expect(dictionary.getByRole('heading', { name: '进程', level: 2 })).toBeVisible()
    await expect(dictionary.getByRole('heading', { name: '课件摘录' })).toBeVisible()
    await expect(dictionary.getByRole('heading', { name: '学习映射' })).toBeVisible()
    await expect(dictionary.getByText('尚未补全。这里不会用通用套话代替课程约束，补全内容必须逐条关联课件证据。')).toBeVisible()
    await expect(dictionary.getByText('进程是资源分配的基本单位，线程是调度的基本单位。').first()).toBeVisible()
    await verifyView(page, testInfo, 'knowledge-dictionary')
    const dictionaryPixels = await page.screenshot({
      path: testInfo.outputPath('knowledge-dictionary.png'),
    })
    expect(dictionaryPixels.byteLength).toBeGreaterThan(10_000)

    const buildRequests: Array<Record<string, unknown>> = []
    page.on('request', (request) => {
      if (
        request.method() === 'POST' &&
        request.url().endsWith('/api/v1/courses/course-e2e/knowledge-dictionary/jobs')
      ) {
        buildRequests.push(request.postDataJSON() as Record<string, unknown>)
      }
    })
    await dictionary.getByRole('button', { name: '补全当前概念' }).click()
    await expect.poll(() => buildRequests.length).toBe(1)
    expect(buildRequests[0]).toEqual({ concept_keys: ['concept:process'] })

    await page.getByRole('button', { name: '全景图谱' }).click()

    await expect(page.getByLabel('课程概念地图画布')).toBeVisible()
    await expect(page.getByRole('complementary', { name: '节点详情' })).toContainText('进程')
  })

  test('mobile centers the current concept without shrinking labels below readable scale', async ({
    page,
  }, testInfo) => {
    test.skip(testInfo.project.name !== 'chromium-mobile', 'mobile-only scale contract')
    await expect(page.getByRole('button', { name: '适配当前概念' })).toBeVisible()
    await expect(page.getByRole('button', { name: '查看完整图谱' })).toBeVisible()

    const viewportTransform = await page
      .locator('.react-flow__viewport')
      .evaluate((element) => getComputedStyle(element).transform)
    const matrix = viewportTransform.match(/matrix\(([^)]+)\)/)?.[1]
    const scale = matrix ? Number(matrix.split(',')[0]) : 1
    const baseFontSize = await page
      .locator('.knowledge-node__content strong')
      .first()
      .evaluate((element) => Number.parseFloat(getComputedStyle(element).fontSize))
    expect(baseFontSize * scale).toBeGreaterThanOrEqual(10.5)
  })

  test('shows only outgoing edge labels by default', async ({ page }) => {
    await page.locator('.knowledge-node--concept').filter({ hasText: '进程' }).click()

    const edgeLabels = page.locator('.react-flow__edge-text')
    await expect(edgeLabels.filter({ hasText: '共现' })).toHaveCount(2)
    await page.getByRole('button', { name: '显示全部关系标签' }).click()
    await expect(page.getByRole('button', { name: '隐藏全部关系标签' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
  })
})
