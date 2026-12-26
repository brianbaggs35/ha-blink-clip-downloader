import { test, expect } from './coverage-fixtures'

// The Status tab's activity chart drills down into the Library (BCD-170).
// The chart counts in the add-on's time zone, so the browser is put far from
// it: the day has to be the server's to bound, not the browser's.
test.use({ timezoneId: 'Pacific/Kiritimati' })

test.beforeEach(async ({ page }) => {
  await page.goto('/?tab=library')
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
  await page.locator('.app-nav-tab[data-tab="status"]').click()
  await expect(page.locator('.act-row').first()).toBeVisible()
})

test('every bar opens exactly the clips it counted, and the chip returns to all dates', async ({ page }) => {
  const counts = await page.locator('.act-row .act-count').allTextContents()
  const cards = page.locator('.clip-card')

  for (const [index, count] of counts.entries()) {
    await page.locator('.app-nav-tab[data-tab="status"]').click()
    await page.locator('.act-row .act-bar-wrap').nth(index).click()
    await expect(page.locator('.lib-day-filter')).toContainText('Showing')
    await expect(cards).toHaveCount(Number(count))
  }

  // Sorting keeps the day.
  const lastCount = Number(counts.at(-1))
  await page.locator('.lib-filters-desktop #sort-order').click()
  await page.getByRole('option', { name: '⬇ Oldest' }).click()
  await expect(cards).toHaveCount(lastCount)
  await expect(page.locator('.lib-day-filter')).toBeVisible()

  await page.getByRole('button', { name: 'Clear date filter' }).click()
  await expect(page.locator('.lib-day-filter')).toHaveCount(0)
  const total = counts.reduce((sum, count) => sum + Number(count), 0)
  await expect.poll(() => cards.count()).toBeGreaterThanOrEqual(Math.min(total, 48))
})
