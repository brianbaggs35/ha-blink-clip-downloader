import type { Page, Route } from '@playwright/test'
import { test, expect } from './coverage-fixtures'

// The Backup Cleanup card only exists with a connected Drive account and
// folder, which needs real Google credentials, so Drive's side is scripted.

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

interface Script {
  rules: Record<string, unknown>
  preview: Record<string, unknown>
  limitReached: boolean
  rulesFail: boolean
  saved: unknown[]
}

async function openStorage(page: Page, over: Partial<Script> = {}) {
  const s: Script = {
    rules: {
      retention_days: 0,
      max_size_gb: 0,
      limit_action: 'stop',
      usage: { files: 12, bytes: 3_221_225_472, protected_files: 2, protected_bytes: 5_242_880 },
      last_cleanup: null,
    },
    preview: { available: true, delete_files: 3, delete_bytes: 1_048_576 },
    limitReached: false,
    rulesFail: false,
    saved: [],
    ...over,
  }
  await page.route('**/api/storage/gdrive/settings', (r) =>
    json(r, { client_id: 'id.apps.googleusercontent.com', has_client_secret: true, backup_policy: 'archived_only' }),
  )
  await page.route('**/api/storage/gdrive/status', (r) =>
    json(r, {
      configured: true,
      connected: true,
      needs_reauthorization: false,
      account_email: 'me@example.com',
      folder_id: 'f1',
      folder_name: 'Blink',
      uploads_paused: false,
      pause_reason: '',
    }),
  )
  await page.route('**/api/storage/gdrive/quota', (r) => json(r, { available: false }))
  await page.route('**/api/storage/gdrive/queue', (r) =>
    json(r, {
      connected: true,
      uploads_paused: false,
      pause_reason: '',
      hold_off_reason: '',
      hold_off_seconds: 0,
      pending: 0,
      processing: 0,
      completed: 12,
      failed: 0,
      limit_reached: s.limitReached,
    }),
  )
  await page.route(/\/api\/storage\/gdrive\/queue\/failed/, (r) => json(r, { items: [], total: 0 }))
  await page.route('**/api/storage/gdrive/retention/preview', (r) => json(r, s.preview))
  await page.route('**/api/storage/gdrive/retention', (r) => {
    if (s.rulesFail) return r.fulfill({ status: 500, body: '' })
    if (r.request().method() !== 'PUT') return json(r, s.rules)
    const sent = r.request().postDataJSON() as Record<string, unknown>
    s.saved.push(sent)
    s.rules = { ...s.rules, ...sent }
    return json(r, { saved: true })
  })
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="storage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="storage"]')
  return s
}

const card = (page: Page) => page.locator('.gdrive-retention-card')

test('rules that would delete backups say how many and are only saved once agreed to', async ({ page }) => {
  const s = await openStorage(page)
  await expect(card(page)).toContainText('Backups in this folder: 12 file(s), 3.00 GB.')
  await expect(card(page)).toContainText('2 of them (5.0 MB) belong to protected clips and are never deleted.')

  await card(page).locator('#gdrive-retention-days').fill('30')
  await card(page).getByRole('button', { name: 'Save Cleanup Rules' }).click()
  const dialog = page.getByRole('dialog', { name: 'Delete old backups?' })
  await expect(dialog).toContainText("Saving moves 3 backup(s) (1.0 MB) to Google Drive's trash now.")
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(dialog).toHaveCount(0)
  expect(s.saved).toEqual([])

  await card(page).getByRole('button', { name: 'Save Cleanup Rules' }).click()
  await dialog.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Cleanup rules saved')).toBeVisible()
  expect(s.saved).toEqual([{ retention_days: 30, max_size_gb: 0, limit_action: 'stop' }])
})

test('a size limit offers what to do when it is reached, and the card says when it is', async ({ page }) => {
  const s = await openStorage(page, {
    limitReached: true,
    preview: { available: true, delete_files: 0, delete_bytes: 0 },
  })
  await expect(card(page)).toContainText('The size limit is reached, so new backups are waiting.')
  const action = card(page).locator('.p-select')
  await expect(action).toHaveClass(/p-disabled/)

  await card(page).locator('#gdrive-max-size').fill('2.5')
  await card(page).locator('#gdrive-max-size').press('Tab')
  await action.click()
  await page.getByRole('option', { name: 'Delete the oldest backups' }).click()
  await card(page).getByRole('button', { name: 'Save Cleanup Rules' }).click()

  await expect(page.getByText('Cleanup rules saved')).toBeVisible()
  expect(s.saved).toEqual([{ retention_days: 0, max_size_gb: 2.5, limit_action: 'delete_oldest' }])
})

test('rules that cannot be read are reported instead of shown as off', async ({ page }) => {
  await openStorage(page, { rulesFail: true })
  await expect(card(page)).toContainText('Could not load the cleanup rules.')
  await expect(card(page).getByRole('button', { name: 'Save Cleanup Rules' })).toHaveCount(0)
})
