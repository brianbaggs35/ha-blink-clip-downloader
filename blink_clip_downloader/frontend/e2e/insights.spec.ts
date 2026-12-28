import { test, expect } from './coverage-fixtures'

// The switches write camera_configs.json, which other tabs' specs read, so
// only the scratch camera is changed and it is put back.
const CAMERA = 'Test Scratch'

test('shows what the AI knows and opens the page that changes it', async ({ page }) => {
  await page.goto('/?tab=insights')

  const view = page.locator('#page-insights')
  await expect(view.getByRole('heading', { name: 'Insights' })).toBeVisible()
  await expect(view.getByText(/Set-up: \d of 4 done/)).toBeVisible()
  await expect(view.locator('[data-card="people"]')).toContainText('household member')
  await expect(view.locator('[data-card="ai"]')).toContainText('Offline')
  await expect(view.getByRole('row', { name: new RegExp(CAMERA) })).toBeVisible()

  await view.locator('[data-step="car"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="vehicles"]')

  await page.locator('.app-nav-tab[data-tab="insights"]').click()
  await view.getByRole('button', { name: 'Mark asset' }).click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="assets"]')
})

test('a camera switch is saved and is still set after a reload', async ({ page }) => {
  await page.goto('/?tab=insights')
  const toggle = page.getByRole('switch', { name: `AI analysis for ${CAMERA}` })
  const before = await toggle.isChecked()

  await toggle.click()
  await expect(toggle).toBeChecked({ checked: !before })
  await expect(page.getByText(`${CAMERA} saved`)).toBeVisible()
  await expect(toggle).toBeEnabled()

  await page.reload()
  await expect(toggle).toBeChecked({ checked: !before })

  await toggle.click()
  await expect(toggle).toBeChecked({ checked: before })
  await expect(toggle).toBeEnabled()
})

test('fits a phone', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 780 })
  await page.goto('/?tab=insights')
  await expect(page.locator('#page-insights [data-card="ai"]')).toBeVisible()
  await expect(page.locator('#page-insights').getByRole('switch').first()).toBeVisible()

  await expect
    .poll(() =>
      page.evaluate(() => {
        const view = document.querySelector('#page-insights')!
        return view.scrollWidth - view.clientWidth
      }),
    )
    .toBeLessThanOrEqual(0)
  // The table's last column is reachable without scrolling sideways.
  const pencil = page.getByRole('button', { name: `Edit ${CAMERA}'s description` })
  const box = (await pencil.boundingBox())!
  expect(box.x + box.width).toBeLessThanOrEqual(360)
})
