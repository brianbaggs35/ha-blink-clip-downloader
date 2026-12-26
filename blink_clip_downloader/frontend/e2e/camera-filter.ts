import type { Page } from '@playwright/test'

/** The Library's camera list, as shown on a wide screen. */
export function cameraFilter(page: Page) {
  return page.locator('.lib-filters-desktop .lib-camera-filter')
}

/** Choose a camera from that list: its name, or "All cameras". */
export async function pickCamera(page: Page, name: string) {
  await cameraFilter(page).click()
  await page.getByRole('option', { name: new RegExp(`^${name} \\(\\d+\\)$`) }).click()
}
