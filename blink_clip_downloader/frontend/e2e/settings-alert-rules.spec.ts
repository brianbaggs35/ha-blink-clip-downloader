import type { Page } from '@playwright/test'

import { appApiUrl, test, expect } from './coverage-fixtures'

const RULES = '/api/settings/alert-rules'
const MUTES = '/api/settings/alert-mutes'
const CAMERA = 'Garage'

/** Put back over HTTP: a navigation here would throw away the test's coverage. */
async function reset(page: Page) {
  await page.request.put(appApiUrl(RULES), { data: {} })
  for (const camera of ['', CAMERA]) {
    await page.request.put(appApiUrl(MUTES), { data: { camera, minutes: 0 } })
  }
}

async function openSettings(page: Page) {
  await page.goto('/?tab=library')
  await page.locator('[data-tab="settings"]').click()
  await expect(page.locator('#page-settings').getByRole('heading', { name: 'When to alert' })).toBeVisible()
}

test.describe('Settings: alert rules', () => {
  test.afterEach(async ({ page }) => {
    await reset(page)
  })

  test('saves quiet hours for every camera and a rule of its own for one', async ({ page }) => {
    await openSettings(page)
    const settings = page.locator('#page-settings')
    const all = settings.getByRole('group', { name: 'Rule for all cameras' })
    const save = settings.getByTestId('alert-rules').getByRole('button', { name: 'Save' })
    await expect(save).toBeDisabled()

    await all.getByRole('switch', { name: 'Quiet hours' }).click()
    await all.getByLabel('From').fill('23:00')
    await all.getByLabel('until').fill('06:00')
    await settings.locator('.rules-camera', { hasText: CAMERA }).getByRole('switch', { name: CAMERA }).click()
    const own = settings.getByRole('group', { name: `Rule for ${CAMERA}` })
    await own.getByRole('switch', { name: 'Only when nobody is home' }).click()
    await own.getByRole('combobox').click()
    await page.getByRole('option', { name: 'Critical only' }).click()
    await save.click()

    await expect(page.getByText('Alert rules saved')).toBeVisible()
    await expect(save).toBeDisabled()
    const view = await (await page.request.get(appApiUrl(RULES))).json()
    expect(view.rules.default).toMatchObject({ quiet_enabled: true, quiet_start: '23:00', quiet_end: '06:00' })
    expect(view.rules.cameras[CAMERA]).toMatchObject({ away_only: true, min_severity: 'critical' })
  })

  test('a mute shows on every tab until it is lifted', async ({ page }) => {
    await openSettings(page)
    const settings = page.locator('#page-settings')

    await settings.getByRole('combobox', { name: 'Camera' }).click()
    await page.getByRole('option', { name: CAMERA, exact: true }).click()
    await settings.getByRole('button', { name: 'Mute', exact: true }).click()

    const indicator = page.getByRole('button', { name: `Alerts muted for ${CAMERA}` })
    await expect(indicator).toBeVisible()
    await page.locator('[data-tab="library"]').click()
    await expect(indicator).toBeVisible()
    await indicator.click()

    await settings.getByRole('button', { name: `Unmute ${CAMERA}` }).click()
    await expect(settings.getByText('Nothing is muted.')).toBeVisible()
    await expect(indicator).toBeHidden()
  })

  test('a held alert opens its clip', async ({ page }) => {
    const clips = (await (await page.request.get(appApiUrl('/api/clips'))).json()) as Array<{
      id: string
      camera: string
    }>
    // Nothing is analyzed here, so no alert is ever raised: one is added to
    // the server's real answer.
    await page.route(`**${RULES}`, async (route) => {
      const response = await route.fetch()
      const view = await response.json()
      view.held = [
        {
          at: new Date().toISOString(),
          camera: clips[0].camera,
          clip_id: clips[0].id,
          reason: 'quiet_hours',
          severity: 'suspicious',
        },
      ]
      await route.fulfill({ response, json: view })
    })
    await openSettings(page)

    await page
      .locator('#page-settings')
      .getByRole('button', { name: `Open clip from ${clips[0].camera}` })
      .click()

    await expect(page.locator('.modal-bg.open .modal-title')).toBeVisible()
  })

  test('fits a phone', async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 740 })
    await page.goto('/?tab=library')
    await page.getByRole('button', { name: 'Menu' }).click()
    await page.locator('[data-tab="settings"]').click()
    const tab = page.locator('#page-settings')
    await expect(tab.getByRole('heading', { name: 'When to alert' })).toBeVisible()
    await tab.getByRole('group', { name: 'Rule for all cameras' }).getByRole('switch', { name: 'Quiet hours' }).click()

    expect(await tab.evaluate((element) => element.scrollWidth - element.clientWidth)).toBeLessThanOrEqual(0)
    await tab.getByRole('button', { name: 'Mute', exact: true }).click()
    const indicator = page.getByTestId('mute-indicator')
    await expect(indicator).toBeVisible()
    expect((await indicator.boundingBox())!.width).toBeLessThanOrEqual(48)
  })
})
