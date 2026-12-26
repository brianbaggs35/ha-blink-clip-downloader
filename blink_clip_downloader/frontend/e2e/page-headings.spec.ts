import type { Page } from '@playwright/test'

import { test, expect } from './coverage-fixtures'

/** Where a tab's heading sits and how it looks. */
async function heading(page: Page, tab: string) {
  await page.locator(`[data-tab="${tab}"]`).click()
  return page.locator(`#page-${tab} h2`).evaluate((element) => {
    const box = element.getBoundingClientRect()
    return { left: box.left, top: box.top, size: getComputedStyle(element).fontSize }
  })
}

test.describe('Page headings', () => {
  test('are the same size and start at the same place on every kind of tab', async ({ page }) => {
    await page.goto('/?tab=library')

    const storage = await heading(page, 'storage')
    for (const tab of ['liveview', 'models', 'automations', 'security', 'vehicles']) {
      expect(await heading(page, tab), tab).toEqual(storage)
    }
  })

  test('a long introduction is cut short on a phone and can be opened', async ({ page }) => {
    await page.goto('/?tab=library')
    await page.locator('[data-tab="assets"]').click()
    await page.setViewportSize({ width: 390, height: 844 })

    const text = page.locator('#page-assets .page-intro-text')
    const height = () => text.evaluate((element) => element.getBoundingClientRect().height)
    const more = page.locator('#page-assets').getByRole('button', { name: 'Show more' })
    await expect(more).toBeVisible()
    const cut = await height()

    await more.click()
    const less = page.locator('#page-assets').getByRole('button', { name: 'Show less' })
    await expect(less).toHaveAttribute('aria-expanded', 'true')
    expect(await height()).toBeGreaterThan(cut * 2)

    await less.click()
    expect(await height()).toBe(cut)

    // With room for the whole text there is nothing to press.
    await page.setViewportSize({ width: 1280, height: 800 })
    await expect(page.locator('#page-assets .page-intro-toggle')).toBeHidden()
  })
})
