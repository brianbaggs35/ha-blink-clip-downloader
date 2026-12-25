import type { Locator, Page } from '@playwright/test'
import { test, expect } from './coverage-fixtures'

// Text against what is really behind it, in the browser, in both themes:
// WCAG AA's 4.5:1. The elements are ones that used to fall short.
async function contrastOf(locator: Locator): Promise<number> {
  return locator.evaluate((element) => {
    const rgba = (value: string) => (value.match(/[\d.]+/g) ?? []).map(Number)
    const layers: number[][] = []
    for (let node: Element | null = element; node; node = node.parentElement) {
      const colour = rgba(getComputedStyle(node).backgroundColor)
      const alpha = colour.length === 4 ? colour[3] : 1
      if (alpha === 0) continue
      layers.unshift([colour[0], colour[1], colour[2], alpha])
      if (alpha === 1) break
    }
    const background = layers.reduce(
      (under, [r, g, b, a]) => [r, g, b].map((c, i) => c * a + under[i] * (1 - a)),
      [255, 255, 255],
    )
    const luminance = (colour: number[]) => {
      const [r, g, b] = colour.slice(0, 3).map((value) => {
        const c = value / 255
        return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
      })
      return 0.2126 * r + 0.7152 * g + 0.0722 * b
    }
    const [hi, lo] = [luminance(rgba(getComputedStyle(element).color)), luminance(background)].sort((x, y) => y - x)
    return (hi + 0.05) / (lo + 0.05)
  })
}

async function open(page: Page, tab: string, theme: 'dark' | 'light') {
  await page.addInitScript((value) => localStorage.setItem('blink_theme', value), theme)
  await page.goto(`./?tab=${tab}`)
  await expect(page.locator('body')).toHaveClass(new RegExp(theme))
}

for (const theme of ['dark', 'light'] as const) {
  test(`the sidebar, status colours and security labels are readable in the ${theme} theme`, async ({ page }) => {
    await open(page, 'library', theme)
    const allCameras = page.locator('.app-nav-cam[data-camera="all"]')
    await expect(allCameras).toBeVisible()
    expect(await contrastOf(allCameras.locator('.app-nav-cam-count'))).toBeGreaterThanOrEqual(4.5)

    await open(page, 'status', theme)
    const warning = page.locator('#page-status .val.warn').first()
    await expect(warning).toBeVisible()
    expect(await contrastOf(warning)).toBeGreaterThanOrEqual(4.5)

    await open(page, 'security', theme)
    const label = page.locator('#page-security .security-stat-label').first()
    await expect(label).toBeVisible()
    expect(await contrastOf(label)).toBeGreaterThanOrEqual(4.5)
  })

  test(`the Disarm button is readable in the ${theme} theme`, async ({ page }) => {
    await open(page, 'syncmodule', theme)
    const disarm = page.getByRole('button', { name: 'Disarm Entire System' })
    await expect(disarm).toBeVisible()
    expect(await contrastOf(disarm)).toBeGreaterThanOrEqual(4.5)
  })
}
