import { appApiUrl, test, expect } from './coverage-fixtures'
import type { Page } from '@playwright/test'

// The Storage tab's Archive Age Limit card. Saving and reading the limit go to
// the real server, with a limit no seeded archive is old enough for; the
// figures for archives past a limit are answered for it, since an e2e library
// has none that old.

const URL = '/api/storage/archive/retention'

async function openCard(page: Page) {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="storage"]').click()
  return page.locator('.age-limit-card')
}

async function saveDays(page: Page, days: string) {
  const card = page.locator('.age-limit-card')
  const input = card.getByLabel('Delete archives older than (days)')
  await input.fill(days)
  await input.press('Tab')
  await card.getByRole('button', { name: 'Save Age Limit' }).click()
}

test('an age limit is saved and still there after a reload', async ({ page }) => {
  try {
    const card = await openCard(page)
    await expect(card).toContainText('Every archive is kept.')

    await saveDays(page, '3650')
    await expect(page.getByText('Archive age limit saved')).toBeVisible()
    await expect(card).toContainText('No archive is due for deletion.')

    await openCard(page)
    await expect(card.getByLabel('Delete archives older than (days)')).toHaveValue('3,650')
  } finally {
    await page.request.put(appApiUrl(URL), { data: { retention_days: 0 } })
  }
})

test('a limit that would delete archives is saved only once confirmed', async ({ page }) => {
  const saved: unknown[] = []
  const due = { archives: 2, clips: 14, bytes: 3 * 1024 ** 3, kept_archives: 1 }
  await page.route(`**${URL}/preview`, (route) => route.fulfill({ json: due }))
  await page.route(`**${URL}`, (route) => {
    if (route.request().method() === 'PUT') {
      saved.push(route.request().postDataJSON())
      return route.fulfill({ json: { saved: true } })
    }
    const days = saved.length ? 90 : 0
    return route.fulfill({ json: { available: true, retention_days: days, keep_suspicious: true, due } })
  })
  const card = await openCard(page)
  const dialog = page.getByRole('dialog').or(page.locator('.modal-bg.open'))

  await saveDays(page, '90')
  await expect(dialog).toContainText('2 monthly archive(s) (14 clip(s), 3.00 GB)')
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(dialog).toHaveCount(0)
  expect(saved).toEqual([])

  await saveDays(page, '90')
  await dialog.getByRole('button', { name: 'Confirm' }).click()

  await expect(card).toContainText('will be deleted at the next check for new clips')
  await expect(card).toContainText('Older archive(s) kept: 1.')
  expect(saved).toEqual([{ retention_days: 90 }])
})
