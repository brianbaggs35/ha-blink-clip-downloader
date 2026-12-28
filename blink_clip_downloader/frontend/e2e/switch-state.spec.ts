import type { Page, Route } from '@playwright/test'
import { appPathname, test, expect } from './coverage-fixtures'

// A switch for a setting on the add-on must show what the add-on holds, also
// when the change asked for is refused or cancelled. PrimeVue's ToggleSwitch
// keeps the clicked position unless its value changes, which is what this is for.

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

const HOME = {
  name: 'Hub One',
  network_id: 11,
  serial: null,
  version: null,
  status: 'online',
  online: true,
  armed: false,
  region_id: null,
  local_storage: false,
  cameras: [
    {
      id: '1',
      name: 'Porch',
      armed: true,
      online: true,
      battery_state: null,
      battery_level: null,
      wifi_strength: null,
      type: 'catalina',
    },
  ],
}

async function openSyncModule(page: Page, armed: boolean) {
  await page.route('**/api/sync-modules', (route) => json(route, [{ ...HOME, armed }]))
  await page.route('**/api/sync-modules/schedules', (route) => {
    if (route.request().method() === 'PUT') return route.fulfill({ status: 500, body: '' })
    return json(route, {
      schedules: [
        {
          id: 'night',
          name: 'Nightly',
          enabled: true,
          action: 'arm',
          time: '22:00',
          days: [0, 1, 2, 3, 4, 5, 6],
          scope: 'system',
          sync_module: '',
          network_id: '',
        },
      ],
      outcomes: {},
      clock: { now: '2026-01-01T12:00:00', timezone: 'UTC' },
    })
  })
  await page.route(
    (url) => /^\/api\/sync-modules\/.+\/arm$/.test(appPathname(url.toString())),
    (route) => route.fulfill({ status: 502, body: '' }),
  )
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="syncmodule"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="syncmodule"]')
}

test('a refused arm or disarm leaves every switch showing the real state', async ({ page }) => {
  await openSyncModule(page, false)
  const module = page.getByRole('switch', { name: 'Arm Hub One' })
  await module.click()
  await expect(page.getByText('Failed to arm Hub One', { exact: true })).toBeVisible()
  await expect(module).not.toBeChecked()

  const camera = page.getByRole('switch', { name: 'Disarm Porch' })
  await camera.click()
  await expect(page.getByText('Failed to disarm Porch', { exact: true })).toBeVisible()
  await expect(camera).toBeChecked()

  const schedule = page.getByRole('switch', { name: 'Turn off Nightly' })
  await schedule.click()
  await expect(page.getByText('Could not save the schedules.')).toBeVisible()
  await expect(schedule).toBeChecked()
})

test('a cancelled disarm leaves the switch on', async ({ page }) => {
  await openSyncModule(page, true)
  const module = page.getByRole('switch', { name: 'Disarm Hub One' })
  await module.click()
  await expect(page.getByText('Disarm the entire system?')).toBeVisible()
  await expect(module).toBeChecked()
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(module).toBeChecked()
})

test('a refused approval leaves the switch as it was', async ({ page }) => {
  await page.route('**/api/ai/faces', (route) =>
    json(route, {
      available: true,
      recognition_enabled: true,
      analysis_enabled: true,
      faces: [
        {
          id: 1,
          name: 'Amy',
          approved: true,
          camera: null,
          frame_width: 640,
          has_thumbnail: false,
          created_at: '2026-01-01T00:00:00Z',
          warning: null,
        },
      ],
      frame_width: 640,
    }),
  )
  await page.route('**/api/ai/faces/people', (route) => route.fulfill({ status: 500, body: '' }))
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="biometrics"]').click()
  const approved = page.getByRole('switch', { name: 'Approved for alert bypass' })
  await approved.click()
  await expect(page.getByText(/Failed to update approval/)).toBeVisible()
  await expect(approved).toBeChecked()
})
