import { test, expect } from './coverage-fixtures'

// The Library's back-to-top button floats over the grid, and only the grid:
// PrimeVue's own z-index for it is above every dialog. Read-only.

test.use({ viewport: { width: 900, height: 500 } })

test('the back-to-top button stays under the open clip player and still works', async ({ page }) => {
  await page.goto('/?tab=library')
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
  const grid = page.locator('.lib-main')
  const cards = page.locator('.clip-card')
  await expect(cards.first()).toBeVisible()
  await grid.evaluate((el) => el.scrollTo(0, el.scrollHeight))

  const button = page.locator('.lib-main .p-scrolltop')
  await expect(button).toBeVisible()
  const box = await button.boundingBox()
  const centre = { x: box!.x + box!.width / 2, y: box!.y + box!.height / 2 }
  const onTop = () =>
    page.evaluate(({ x, y }) => {
      const hit = document.elementFromPoint(x, y)
      if (hit?.closest('.p-scrolltop')) return 'button'
      return hit?.closest('.modal-bg') ? 'player' : 'other'
    }, centre)
  await expect.poll(onTop).toBe('button')

  await cards.last().click({ position: { x: 30, y: 30 } })
  await expect(page.locator('.modal-bg.open')).toHaveCount(1)
  await expect.poll(onTop).toBe('player')

  await page.locator('.modal-bg.open .modal-close').click()
  await button.click()
  await expect.poll(() => grid.evaluate((el) => el.scrollTop)).toBe(0)
})
