import type { Page } from '@playwright/test'
import { test, expect } from './coverage-fixtures'

// The server's readings are fixed (see e2e_fixtures.health_snapshot): Front
// Door is healthy, Backyard's Wi-Fi is weak, Garage is offline and the Sync
// Module is online. Alerts are off, as they are by default.
async function openStatus(page: Page) {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="status"]').click()
  return page.getByTestId('camera-health')
}

test('says which cameras are offline or have weak Wi-Fi', async ({ page }) => {
  const card = await openStatus(page)
  const row = (name: string) => card.locator('.status-row', { hasText: name }).locator('.val')

  await expect(row('Sync Module Home')).toHaveText('Healthy')
  await expect(row('Front Door')).toHaveText('Healthy')
  await expect(row('Backyard')).toContainText('Weak Wi-Fi (-80 dBm)')
  await expect(row('Backyard')).toHaveClass(/warn/)
  await expect(row('Garage')).toContainText('Offline')
  await expect(row('Garage')).toHaveClass(/err/)
  await expect(card).toContainText('Alerts are off')
})

test('says how long a problem has to last once alerts are on', async ({ page }) => {
  await page.route('**/api/camera-health', (route) =>
    route.fulfill({
      json: {
        alerts_enabled: true,
        wait_minutes: 15,
        devices: [{ kind: 'camera', name: 'Garage', status: 'module_offline', since: null, wifi: null }],
      },
    }),
  )
  const card = await openStatus(page)

  await expect(card.locator('.status-row .val')).toHaveText('Sync Module offline')
  await expect(card).toContainText('lasted 15 minutes')
})
