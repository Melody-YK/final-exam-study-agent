import { expect, type Page, type TestInfo } from '@playwright/test'

export async function verifyView(page: Page, testInfo: TestInfo, name: string) {
  const pixels = await page.screenshot({
    fullPage: true,
    path: testInfo.outputPath(`${name}.png`),
  })
  expect(pixels.byteLength, `${name} screenshot should be nonblank`).toBeGreaterThan(10_000)

  const layout = await page.evaluate(() => {
    const activeRoot = document.querySelector<HTMLElement>('[role="dialog"]') ?? document.body
    const visible = (element: HTMLElement) => {
      const style = getComputedStyle(element)
      const rect = element.getBoundingClientRect()
      return (
        style.display !== 'none' &&
        style.visibility !== 'hidden' &&
        Number(style.opacity) !== 0 &&
        rect.width > 0 &&
        rect.height > 0
      )
    }
    const controls = Array.from(
      activeRoot.querySelectorAll<HTMLElement>('a, button, input, select, textarea'),
    ).filter(visible)
    // The development-only theme switcher is a floating dev toolbar rather than product
    // chrome, so it is exempt from the overlap gate it would otherwise always trip.
    const productControls = controls.filter((element) => !element.closest('.theme-switcher'))
    const fixedLayer = (element: HTMLElement) => {
      let current: HTMLElement | null = element
      while (current && current !== activeRoot) {
        const position = getComputedStyle(current).position
        if (position === 'fixed' || position === 'sticky') return current
        current = current.parentElement
      }
      return null
    }
    const overlaps: string[] = []
    for (let index = 0; index < productControls.length; index += 1) {
      const left = productControls[index]
      if (!left) continue
      const leftRect = left.getBoundingClientRect()
      for (let otherIndex = index + 1; otherIndex < productControls.length; otherIndex += 1) {
        const right = productControls[otherIndex]
        if (!right || left.contains(right) || right.contains(left)) continue
        const leftLayer = fixedLayer(left)
        const rightLayer = fixedLayer(right)
        if ((leftLayer === null) !== (rightLayer === null)) continue
        const rightRect = right.getBoundingClientRect()
        const overlapWidth = Math.min(leftRect.right, rightRect.right) - Math.max(leftRect.left, rightRect.left)
        const overlapHeight = Math.min(leftRect.bottom, rightRect.bottom) - Math.max(leftRect.top, rightRect.top)
        if (overlapWidth > 1 && overlapHeight > 1) {
          overlaps.push(
            `${left.getAttribute('aria-label') ?? left.textContent?.trim() ?? left.tagName} <> ${right.getAttribute('aria-label') ?? right.textContent?.trim() ?? right.tagName}`,
          )
        }
      }
    }
    const clippedControls = productControls
      .filter((element) => !['TEXTAREA', 'INPUT', 'SELECT'].includes(element.tagName))
      .filter(
        (element) =>
          element.scrollWidth > element.clientWidth + 1 || element.scrollHeight > element.clientHeight + 1,
      )
      .map(
        (element) =>
          element.getAttribute('aria-label') ?? element.textContent?.trim() ?? element.tagName,
      )

    return {
      viewport: window.innerWidth,
      bodyWidth: document.body.scrollWidth,
      rootWidth: document.documentElement.scrollWidth,
      visibleText: activeRoot.innerText.trim().length,
      overlaps,
      clippedControls,
    }
  })

  expect(layout.visibleText, `${name} should contain visible content`).toBeGreaterThan(20)
  expect(layout.bodyWidth, `${name} body should not overflow`).toBeLessThanOrEqual(layout.viewport + 1)
  expect(layout.rootWidth, `${name} root should not overflow`).toBeLessThanOrEqual(layout.viewport + 1)
  expect(layout.overlaps, `${name} interactive controls should not overlap`).toEqual([])
  expect(layout.clippedControls, `${name} control labels should not clip`).toEqual([])
}
