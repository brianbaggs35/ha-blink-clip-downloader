import { test, expect } from './coverage-fixtures'

// The Library search against the real backend and its real full-text index.
// Read-only: it searches what scripts/standalone_server.py seeded, chiefly the
// security events on e2e-clip-004 (Backyard: loitering) and e2e-clip-005
// (Garage: a possible impact), which no other spec re-analyzes.

test.beforeEach(async ({ page }) => {
  await page.goto('/?tab=library')
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
})

test('finds a clip by what was seen in it, marks the words and sorts by relevance', async ({ page }) => {
  const search = page.locator('#search')
  const sort = page.locator('#sort-order')
  const cards = page.locator('.clip-card')

  await search.fill('loitering')
  await expect(cards).toHaveCount(1)
  await expect(cards.locator('.clip-camera')).toHaveText('Backyard')
  await expect(cards.locator('.clip-snippet')).toContainText('Detected:')
  await expect(cards.locator('.clip-snippet mark')).toHaveText(['loitering'])

  // The default date range still applies, and the page says so.
  const scope = page.getByTestId('search-scope')
  await expect(scope).toContainText('Searching only clips from the last 7 days.')
  await scope.getByRole('button', { name: 'Search all time' }).click()
  await expect(scope).toBeHidden()
  await expect(cards).toHaveCount(1)

  // Relevance is there to choose only while something is searched for.
  await sort.click()
  await page.getByRole('option', { name: '🔎 Relevance' }).click()
  await search.fill('"impact candidate"')
  await expect(cards.locator('.clip-camera')).toHaveText(['Garage'])
  await expect(cards.locator('.clip-snippet mark')).toHaveText(['impact', 'candidate'])

  await search.fill('')
  await expect(sort).toContainText('Newest')
  await expect(page.locator('.clip-snippet')).toHaveCount(0)
  await sort.click()
  await expect(page.getByRole('option', { name: '🔎 Relevance' })).toHaveCount(0)
})

test('still finds clips by part of a camera name, and odd input finds nothing without failing', async ({ page }) => {
  const search = page.locator('#search')
  const cameras = page.locator('.clip-card .clip-camera')

  await search.fill('arag')
  await expect(cameras.first()).toHaveText('Garage')
  await expect.poll(async () => new Set(await cameras.allTextContents())).toEqual(new Set(['Garage']))

  await search.fill('"<b>&%\' OR 1=1 --')
  await expect(page.getByText('No clips found')).toBeVisible()
  await expect(page.getByText('Failed to load clips')).toBeHidden()
})
