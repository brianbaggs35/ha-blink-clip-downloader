import { test, expect } from './coverage-fixtures'
import { cameraFilter, pickCamera } from './camera-filter'

// The sidebar is the one thing in this app that is always mounted, so it
// keeps the camera list current, and that owns two jobs nothing else does: keeping the Library's
// camera filter honest when the camera list itself changes underneath it,
// and telling the rest of the app to reload when it does. A camera renamed
// on the Blink side is a real, recurring source of bugs here -- every
// camera-name-keyed surface has had a version of it -- so these drive the
// rename through the real UI rather than trusting the unit tests alone.

const CAMERAS = [
  { camera: 'Front Door', total: 4 },
  { camera: 'Back Yard', total: 4 },
  { camera: 'Driveway', total: 4 },
]

/** Serve *cameras* from /api/cameras until the test changes its mind. */
async function serveCameras(page: import('@playwright/test').Page, get: () => unknown[]) {
  await page.route('**/api/cameras', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(get()),
    })
  })
}

test('the camera is chosen on the Library page, and stays chosen across tabs', async ({ page }) => {
  await page.goto('/?tab=library')
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
  await expect(page.locator('.app-nav [data-camera]')).toHaveCount(0)

  await pickCamera(page, 'Front Door')
  await expect(page.locator('.clip-card').first()).toContainText('Front Door')

  await page.locator('.app-nav-tab[data-tab="models"]').click()
  await page.locator('.app-nav-tab[data-tab="library"]').click()
  await expect(cameraFilter(page)).toContainText('Front Door')
})

test('on a phone the chosen camera is named while the filters are folded away', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/?tab=library')
  await page.waitForSelector('.lib-filters-mobile')
  await page.getByRole('button', { name: 'Search & Filters' }).click()
  const filters = page.locator('.lib-filters-mobile')
  await filters.locator('.lib-camera-filter').click()
  await page.getByRole('option', { name: /^Garage \(\d+\)$/ }).click()
  await page.getByRole('button', { name: 'Search & Filters' }).click()

  const chip = page.locator('.lib-camera-chip')
  await expect(chip).toContainText('Camera: Garage')
  expect(await page.locator('#page-library').evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0)
  await chip.getByRole('button', { name: 'Show all cameras' }).click()
  await expect(chip).toHaveCount(0)
})

test('a camera renamed on the Blink side carries the Library filter over to its new name', async ({ page }) => {
  let cameras: unknown[] = [...CAMERAS]
  await serveCameras(page, () => cameras)

  await page.goto('/?tab=library')
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
  await pickCamera(page, 'Back Yard')
  await expect(cameraFilter(page)).toContainText('Back Yard')

  // Exactly one camera vanished and exactly one appeared: that is a rename,
  // and leaving the filter pointing at a name that no longer exists would
  // show the user an empty Library with no explanation.
  cameras = [
    { camera: 'Front Door', total: 4 },
    { camera: 'Rear Garden', total: 4 },
    { camera: 'Driveway', total: 4 },
  ]

  await expect(cameraFilter(page)).toContainText('Rear Garden', { timeout: 20000 })
  await cameraFilter(page).click()
  await expect(page.getByRole('option', { name: /^Back Yard/ })).toHaveCount(0)
})

test('a camera that disappears among several new ones falls back to all cameras', async ({ page }) => {
  let cameras: unknown[] = [...CAMERAS]
  await serveCameras(page, () => cameras)

  await page.goto('/?tab=library')
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
  await pickCamera(page, 'Back Yard')
  await expect(cameraFilter(page)).toContainText('Back Yard')

  // Two new names: which (if either) is the rename is unknowable, so
  // guessing one would silently show the wrong camera's clips.
  cameras = [
    { camera: 'Front Door', total: 4 },
    { camera: 'Side Gate', total: 2 },
    { camera: 'Rear Garden', total: 4 },
    { camera: 'Driveway', total: 4 },
  ]

  await expect(cameraFilter(page)).toContainText('All cameras', { timeout: 20000 })
})

test('the camera list going away entirely leaves the filter with its last known cameras', async ({ page }) => {
  let fail = false
  await page.route('**/api/cameras', async (route) => {
    if (fail) return route.fulfill({ status: 500, contentType: 'application/json', body: '{}' })
    return route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(CAMERAS),
    })
  })

  await page.goto('/?tab=library')
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
  await cameraFilter(page).click()
  const driveway = page.getByRole('option', { name: /^Driveway/ })
  await expect(driveway).toHaveCount(1)
  await page.keyboard.press('Escape')

  // A transient backend blip must not empty the list out from under
  // someone mid-task.
  fail = true
  await page.waitForTimeout(12000)
  await cameraFilter(page).click()
  await expect(driveway).toHaveCount(1)
  await expect(page.getByRole('option', { name: /^Front Door/ })).toHaveCount(1)
})
