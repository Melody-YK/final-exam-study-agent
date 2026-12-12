import { expect, test } from '@playwright/test'

import { installMockApi } from './mockApi'
import { verifyView } from './visualChecks'

test('concept map stays legible in the expanded, core, and folded-panel views', async ({
  page,
}, testInfo) => {
  await installMockApi(page, { knowledgeGraphScale: 'large' })
  await page.goto('/graph')
  await expect(page.getByRole('heading', { name: '课程概念地图' })).toBeVisible()
  await expect(page.getByLabel('课程概念地图画布')).toBeVisible()
  await expect(page.locator('.knowledge-node--concept')).toHaveCount(69)

  await verifyView(page, testInfo, 'concept-map-expanded-default')
  const expandedPixels = await page.screenshot({ fullPage: true })

  await page.getByRole('button', { name: '只看核心概念' }).click()
  await expect(page.locator('.knowledge-node--concept')).toHaveCount(35)
  await verifyView(page, testInfo, 'concept-map-core')
  const corePixels = await page.screenshot({ fullPage: true })
  expect(Buffer.compare(corePixels, expandedPixels)).not.toBe(0)

  await page.getByRole('button', { name: '显示更多' }).click()
  await expect(page.locator('.knowledge-node--concept')).toHaveCount(69)
  await page.waitForTimeout(350)

  // The expanded layout re-packs every cluster: no node may land on top of another one.
  const nodeCollisions = await page.evaluate(() => {
    const canvas = document.querySelector<HTMLElement>('.knowledge-graph-canvas')?.getBoundingClientRect()
    const nodes = Array.from(document.querySelectorAll<HTMLElement>('.react-flow__node')).filter(
      (node) => {
        if (!canvas) return true
        const rect = node.getBoundingClientRect()
        return (
          rect.right > canvas.left &&
          rect.left < canvas.right &&
          rect.bottom > canvas.top &&
          rect.top < canvas.bottom
        )
      },
    )
    const collisions: Array<Record<string, unknown>> = []
    for (let index = 0; index < nodes.length; index += 1) {
      const left = nodes[index]?.getBoundingClientRect()
      if (!left) continue
      for (let otherIndex = index + 1; otherIndex < nodes.length; otherIndex += 1) {
        const right = nodes[otherIndex]?.getBoundingClientRect()
        if (!right) continue
        const overlapWidth = Math.min(left.right, right.right) - Math.max(left.left, right.left)
        const overlapHeight = Math.min(left.bottom, right.bottom) - Math.max(left.top, right.top)
        if (overlapWidth > 1 && overlapHeight > 1) {
          collisions.push({
            left: nodes[index]?.textContent ?? '',
            right: nodes[otherIndex]?.textContent ?? '',
            leftRect: { x: left.x, y: left.y, width: left.width, height: left.height },
            rightRect: { x: right.x, y: right.y, width: right.width, height: right.height },
          })
        }
      }
    }
    return collisions
  })
  expect(nodeCollisions).toEqual([])

  await verifyView(page, testInfo, 'concept-map-expanded')
  const repackedPixels = await page.screenshot({ fullPage: true })
  expect(repackedPixels.byteLength).toBeGreaterThan(10_000)

  await page.getByRole('button', { name: '隐藏控制面板' }).click()
  await verifyView(page, testInfo, 'concept-map-panels-folded')
})
