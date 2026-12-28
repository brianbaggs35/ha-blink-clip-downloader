import { test, expect } from './coverage-fixtures'
import type { Page } from '@playwright/test'

// The add-on publishes sensors for itself and for each camera. The builders
// name them from the camera list the backend really returns, so this is the
// part that only a browser against a real backend can show.
async function openAutomations(page: Page, tab?: string) {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="automations"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="automations"]')
  if (tab) await page.getByRole('tab', { name: tab }).click()
}

test('the lights recipe follows every camera, then only the chosen one', async ({ page }) => {
  await openAutomations(page)
  await page.locator('.recipe-listbox').getByText('Keep lights on while a camera is flagged').click()
  const preview = page.locator('.code-block')
  await expect(preview).toContainText('binary_sensor.blink_front_door_suspicious')
  await expect(preview).toContainText('binary_sensor.blink_backyard_suspicious')

  await page.locator('.recipe-field-cameras .p-multiselect').click()
  await page.getByRole('option', { name: 'Front Door' }).click()
  await page.keyboard.press('Escape')

  await expect(preview).toContainText('binary_sensor.blink_front_door_suspicious')
  await expect(preview).not.toContainText('binary_sensor.blink_backyard_suspicious')
})

test('the dashboard can add the suspicious activity cards', async ({ page }) => {
  await openAutomations(page, 'Dashboards')
  const view = page.locator('.code-block').nth(1)
  await expect(view).not.toContainText('_suspicious')

  await page.getByRole('switch', { name: 'Include suspicious activity' }).click()

  await expect(view).toContainText('binary_sensor.blink_front_door_suspicious')
  await expect(view).toContainText('image.blink_front_door_last_frame')
  await expect(view).toContainText('sensor.blink_downloader_failed_analyses')
})

test('the entity reference lists the new sensors', async ({ page }) => {
  await openAutomations(page, 'Entities & Events')

  await expect(page.getByText('binary_sensor.blink_<camera>_suspicious', { exact: true })).toBeVisible()
  await expect(page.getByText('binary_sensor.blink_downloader_connected', { exact: true })).toBeVisible()
})
