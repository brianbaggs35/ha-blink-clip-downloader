import { appApiUrl, test, expect } from './coverage-fixtures'
import type { Page } from '@playwright/test'

// The Biometrics tab's Detection settings window, against the real API: what
// is changed there is saved, comes back, and can be put back. Every test
// leaves the settings as the add-on configuration gives them, since other
// specs share this server.

const URL = '/api/ai/detection-settings'
const EVERY_SETTING = [
  'face_bypass_enabled',
  'strict_stranger_check',
  'min_face_sightings',
  'ignore_unclear_faces',
  'name_people_in_summaries',
  'routine_door_use',
  'alert_min_confidence',
  'risk_alert_threshold',
]

async function reset(page: Page) {
  const data = Object.fromEntries(EVERY_SETTING.map((name) => [name, null]))
  await page.request.put(appApiUrl(URL), { data })
}

async function stored(page: Page) {
  return (await page.request.get(appApiUrl(URL))).json()
}

async function openSettings(page: Page) {
  await page.locator('.biometrics-page button[aria-label="Detection settings"]').click()
  const dialog = page.getByRole('dialog', { name: 'Detection settings' })
  await expect(dialog.getByRole('heading', { name: 'Clearing clips' })).toBeVisible()
  return dialog
}

async function openBiometrics(page: Page) {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="biometrics"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="biometrics"]')
}

test.beforeEach(async ({ page }) => {
  await reset(page)
})

test.afterEach(async ({ page }) => {
  await reset(page)
})

test('saves what was changed, keeps it, and can go back to the defaults', async ({ page }) => {
  const before = await stored(page)
  await openBiometrics(page)
  let dialog = await openSettings(page)

  const save = dialog.getByRole('button', { name: 'Save' })
  const bypass = dialog.getByRole('switch', { name: 'Clear a clip when an approved face is recognized' })
  const strict = dialog.getByRole('switch', { name: 'Check who is there at each moment' })
  await expect(bypass).toBeChecked()
  await expect(strict).toBeChecked()
  await expect(save).toBeDisabled()

  await bypass.click()
  await dialog.getByRole('combobox', { name: 'An approved face must be seen in at least' }).waitFor()
  const risk = dialog.getByRole('spinbutton', { name: 'Flag a clip anyway at this security score' })
  await risk.fill('40')
  await risk.press('Tab')
  await expect(dialog.getByText('Changed from the add-on configuration')).toBeVisible()
  await save.click()

  await expect(page.getByText('Detection settings saved').last()).toBeVisible()
  await expect(dialog).toHaveCount(0)
  const after = await stored(page)
  expect(after.changed).toEqual(['face_bypass_enabled', 'risk_alert_threshold'])
  expect(after.settings.face_bypass_enabled).toBe(false)
  expect(after.settings.risk_alert_threshold).toBe(40)

  dialog = await openSettings(page)
  await expect(
    dialog.getByRole('switch', { name: 'Clear a clip when an approved face is recognized' }),
  ).not.toBeChecked()
  await dialog.getByRole('button', { name: 'Use defaults' }).click()
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(dialog).toHaveCount(0)
  expect((await stored(page)).settings).toEqual(before.settings)
})

test('discards changes on Cancel and refuses a value out of range', async ({ page }) => {
  await openBiometrics(page)
  const dialog = await openSettings(page)

  await dialog.getByRole('switch', { name: 'Name recognized people in summaries' }).click()
  await dialog.getByRole('button', { name: 'Cancel' }).click()

  await expect(dialog).toHaveCount(0)
  expect((await stored(page)).changed).toEqual([])
  const refused = await page.request.put(appApiUrl(URL), { data: { risk_alert_threshold: 500 } })
  expect(refused.status()).toBe(400)
  expect(await refused.text()).toContain('risk_alert_threshold must be a whole number from 0 to 100')
})

test('fits a phone, with the button beside the title', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 })
  await page.goto('/?kiosk=1&tab=biometrics')
  const dialog = await openSettings(page)

  const box = (await dialog.boundingBox())!
  expect(box.x).toBeGreaterThanOrEqual(0)
  expect(box.x + box.width).toBeLessThanOrEqual(320)
  const overflow = await dialog.locator('.p-dialog-content').evaluate((el) => el.scrollWidth - el.clientWidth)
  expect(overflow).toBeLessThanOrEqual(0)
  await expect(dialog.getByRole('button', { name: 'Save' })).toBeInViewport()
})
