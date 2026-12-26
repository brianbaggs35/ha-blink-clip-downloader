import { test, expect } from './coverage-fixtures'

test.describe('The menu on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 } })

  test('every tab is behind one menu button, by name', async ({ page }) => {
    await page.goto('/?tab=library')
    const nav = page.locator('.app-nav')
    const menu = nav.getByRole('button', { name: 'Menu', exact: true })
    await expect(nav.locator('.app-nav-current')).toHaveText('Library')
    await expect(nav.locator('[data-tab="security"]')).toBeHidden()
    // One row: the header no longer takes three.
    expect((await nav.boundingBox())!.height).toBeLessThan(70)

    await menu.click()
    const tab = nav.locator('[data-tab="security"]')
    await expect(tab).toHaveText('Security Events')
    await expect(nav.locator('[data-camera="all"]')).toBeVisible()
    await expect(nav.getByText('About', { exact: true })).toBeVisible()
    await tab.click()

    await expect(tab).toBeHidden()
    await expect(nav.locator('.app-nav-current')).toHaveText('Security Events')
    await expect(page.locator('#page-security h2')).toBeVisible()

    await menu.click()
    await page.keyboard.press('Escape')
    await expect(tab).toBeHidden()
    await expect(menu).toBeFocused()
  })

  test('sections open and close by touch size, and every link can be reached', async ({ page }) => {
    await page.goto('/?tab=library')
    const nav = page.locator('.app-nav')
    await nav.getByRole('button', { name: 'Menu', exact: true }).click()

    const heading = nav.getByRole('button', { name: 'Artificial Intelligence', exact: true })
    expect((await heading.boundingBox())!.height).toBeGreaterThanOrEqual(44)
    await heading.click()
    await expect(nav.locator('[data-tab="models"]')).toBeHidden()
    await heading.click()
    await expect(nav.locator('[data-tab="models"]')).toBeVisible()

    // The menu scrolls: nothing is cut off at the bottom or the side.
    for (const last of [nav.locator('[data-tab="settings"]'), nav.getByRole('button', { name: 'About this app' })]) {
      await last.scrollIntoViewIfNeeded()
      await expect(last).toBeInViewport({ ratio: 1 })
    }
    expect(await nav.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true)
  })

  test('the narrowest phone fits, and a wide screen gets the sidebar back', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 640 })
    await page.goto('/?tab=library')
    const nav = page.locator('.app-nav')
    for (const name of ['Refresh', 'Sync', 'Menu']) {
      await expect(nav.getByRole('button', { name, exact: true })).toBeInViewport({ ratio: 1 })
    }

    await nav.getByRole('button', { name: 'Menu', exact: true }).click()
    expect(await nav.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true)

    await page.setViewportSize({ width: 1280, height: 800 })
    await expect(nav.getByRole('button', { name: 'Menu', exact: true })).toBeHidden()
    await expect(nav.locator('[data-tab="security"]')).toBeVisible()
  })
})
