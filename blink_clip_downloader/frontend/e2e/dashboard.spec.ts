import { test, expect } from './coverage-fixtures'

// The Dashboard is where the app opens. Its figures come from clips seeded a
// few hours before the run, so how many fall on "today" depends on the time of
// day; only what holds at any hour is asserted.

test.beforeEach(async ({ page }) => {
  await page.goto('/')
  await page.waitForSelector('.app-nav-tab.active[data-tab="dashboard"]')
})

test('is the first page, at the top of the menu, with its figures drawn', async ({ page }) => {
  await expect(page.locator('.app-nav-tab').first()).toHaveText('Dashboard')
  const dashboard = page.locator('#page-dashboard')
  await expect(dashboard.getByRole('heading', { name: /^Good (morning|afternoon|evening)$/ })).toBeVisible()
  await expect(dashboard.locator('[data-tile="clips"]')).toContainText('Clips today')
  await expect(dashboard.getByTestId('dash-arm')).toHaveText(/Armed|Disarmed/)
  await expect(dashboard.getByRole('img', { name: /Clips in each of the past 24 hours/ })).toBeVisible()
  for (const camera of ['Front Door', 'Backyard', 'Garage']) {
    await expect(dashboard.locator('section[aria-labelledby="dash-cameras"]')).toContainText(camera)
  }
})

test('leads from a low battery to the Status page', async ({ page }) => {
  await page.getByRole('button', { name: 'Details: Backyard battery is low' }).click()

  await expect(page.locator('.app-nav-tab.active[data-tab="status"]')).toBeVisible()
  await expect(page.locator('#battery-strip')).toBeVisible()
})

test('opens a clip that needs a look over the Dashboard', async ({ page }) => {
  // Nothing seeded has been analyzed, so one is added to the real answer.
  await page.route('**/api/dashboard', async (route) => {
    const response = await route.fetch()
    const body = await response.json()
    body.attention = [
      {
        clip_id: 'e2e-clip-000',
        camera: 'Front Door',
        timestamp: new Date().toISOString(),
        summary: 'A stranger at the door',
      },
    ]
    await route.fulfill({ response, json: body })
  })
  await page.reload()

  await page.getByRole('button', { name: 'Review: A stranger at the door' }).click()

  await expect(page.locator('.modal-bg.open')).toBeVisible()
  await page.locator('.modal-bg.open .modal-close').click()
  await expect(page.locator('.app-nav-tab.active[data-tab="dashboard"]')).toBeVisible()
})

for (const width of [360, 390]) {
  test(`fits a ${width}px phone without scrolling sideways`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 })
    await expect(page.locator('#page-dashboard [data-tile="clips"]')).toBeVisible()

    // Polled: the charts redraw a moment after the window changes size.
    const overflow = () => page.locator('#page-dashboard').evaluate((el) => el.scrollWidth - el.clientWidth)
    await expect.poll(overflow).toBe(0)
    const tiles = await page
      .locator('#page-dashboard .dash-tile')
      .evaluateAll((nodes) => nodes.map((node) => Math.round(node.getBoundingClientRect().top)))
    expect(tiles[0]).toBe(tiles[1])
  })
}
