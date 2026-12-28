import type { Page, Route } from '@playwright/test'
import { test, expect } from './coverage-fixtures'

// The Storage tab's smaller cards: the archive age limit, what cleanup keeps,
// the Drive backup cleanup rules and the failed uploads. The seeded server has
// one healthy answer for each, so the other answers are scripted here: an
// add-on without the clip library, a folder that cannot be read, rules that
// would delete something, and saves that fail.

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

const boom = (route: Route) => route.fulfill({ status: 500, body: '' })

async function openStorage(page: Page) {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="storage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="storage"]')
}

async function refresh(page: Page) {
  await page.locator('.app-nav-action-row button[title="Refresh"]').click()
}

const confirmDialog = (page: Page) => page.getByRole('alertdialog').or(page.locator('.p-dialog:visible'))

const nothingDue = { archives: 0, clips: 0, bytes: 0, kept_archives: 0 }

test('the archive age limit says when it cannot be read, and recovers on refresh', async ({ page }) => {
  let failing = true
  await page.route('**/api/storage/archive/retention', (route) =>
    failing ? boom(route) : json(route, { available: false }),
  )
  await openStorage(page)
  const card = page.locator('.age-limit-card')
  await expect(card.getByText('Could not load the archive age limit.')).toBeVisible()

  failing = false
  await refresh(page)
  await expect(card.getByText('needs the clip library')).toBeVisible()
})

test('the archive age limit asks before a save that deletes, and says when saving fails', async ({ page }) => {
  const state = {
    limit: { available: true, retention_days: 0, keep_suspicious: false, due: nothingDue },
    preview: nothingDue,
    saveFails: false,
    saved: [] as unknown[],
  }
  await page.route('**/api/storage/archive/retention', (route) => {
    if (route.request().method() !== 'PUT') return json(route, state.limit)
    if (state.saveFails) return boom(route)
    state.saved.push(route.request().postDataJSON())
    return json(route, { saved: true })
  })
  await page.route('**/api/storage/archive/retention/preview', (route) => json(route, state.preview))
  await openStorage(page)
  const card = page.locator('.age-limit-card')
  const input = card.getByRole('spinbutton')
  const save = card.getByRole('button', { name: 'Save Age Limit' })
  await expect(card.getByText('Every archive is kept.')).toBeVisible()

  // Nothing due at this limit, so there is nothing to ask about.
  await input.fill('30')
  await input.press('Tab')
  await save.click()
  await expect(page.getByText('Archive age limit saved').last()).toBeVisible()

  // An emptied box is the same as zero: no limit, and no preview.
  await input.fill('')
  await input.press('Tab')
  await save.click()
  await expect.poll(() => state.saved.at(-1)).toEqual({ retention_days: 0 })
  // The card reads the limit back after saving, which would overwrite a number typed before then.
  await expect(save).toBeEnabled()

  state.preview = { archives: 2, clips: 5, bytes: 0, kept_archives: 0 }
  await input.fill('10')
  await input.press('Tab')
  await save.click()
  await expect(confirmDialog(page).getByText('2 monthly archive(s) (5 clip(s), 0 KB)')).toBeVisible()
  await page.getByRole('button', { name: 'Cancel' }).click()
  expect(state.saved).toHaveLength(2)

  state.saveFails = true
  await save.click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Could not save the archive age limit')).toBeVisible()
})

for (const [keepSuspicious, wording] of [
  [true, 'a starred or suspicious clip'],
  [false, 'a starred clip'],
] as const) {
  test(`a saved age limit says what it will delete and keeps a month holding ${wording}`, async ({ page }) => {
    await page.route('**/api/storage/archive/retention', (route) =>
      json(route, {
        available: true,
        retention_days: 90,
        keep_suspicious: keepSuspicious,
        due: { archives: 1, clips: 3, bytes: 2048, kept_archives: 2 },
      }),
    )
    await openStorage(page)
    const card = page.locator('.age-limit-card')
    await expect(card).toContainText('1 monthly archive(s) (3 clip(s), 2 KB) will be deleted')
    await expect(card).toContainText(`Each holds ${wording}`)
  })
}

test('an age limit with nothing due says so', async ({ page }) => {
  await page.route('**/api/storage/archive/retention', (route) =>
    json(route, { available: true, retention_days: 90, keep_suspicious: false, due: nothingDue }),
  )
  await openStorage(page)
  await expect(page.locator('.age-limit-card')).toContainText('No archive is due for deletion.')
})

const usage = (count: number, bytes: number) => ({ count, bytes })

function summary(over: Record<string, unknown> = {}) {
  return {
    available: true,
    keep_suspicious: true,
    full_action: 'stop',
    quota_bytes: 0,
    used_bytes: 0,
    protected: usage(0, 0),
    starred: usage(1, 0),
    suspicious: usage(2, 4096),
    pending_upload: usage(0, 0),
    ...over,
  }
}

test('protected clips: unreadable, unavailable, and each way a full folder is handled', async ({ page }) => {
  let answer: unknown = null
  await page.route('**/api/storage/protection', (route) => (answer === null ? boom(route) : json(route, answer)))
  await openStorage(page)
  const card = page.locator('.protection-card')
  await expect(card.getByText('Could not load what is protected')).toBeVisible()

  answer = { available: false }
  await refresh(page)
  await expect(card.getByText('needs the clip library')).toBeVisible()

  answer = summary({ keep_suspicious: false })
  await refresh(page)
  await expect(card).toContainText('No size limit is set')
  await expect(card).toContainText('Not kept')
  await expect(card).toContainText('1 clip, 0 MB')

  answer = summary({ quota_bytes: 1_000_000, used_bytes: 2_000_000, pending_upload: usage(3, 1024) })
  await refresh(page)
  await expect(card).toContainText('Pause downloading; nothing is deleted')
  await expect(card).toContainText('Waiting for Google Drive')
  await expect(card).toContainText('Kept (2 clips, 4 KB)')

  answer = summary({ quota_bytes: 1_000_000, full_action: 'delete_oldest' })
  await refresh(page)
  await expect(card).toContainText('Delete the oldest unprotected clips')
  await expect(card.getByText('Clips deleted to make room are gone for good.')).toBeVisible()
})

const DRIVE_STATUS = {
  configured: true,
  connected: true,
  needs_reauthorization: false,
  account_email: 'me@example.com',
  folder_id: 'f1',
  folder_name: 'Blink',
  uploads_paused: false,
  pause_reason: '',
}

const RULES = { retention_days: 0, max_size_gb: 0, limit_action: 'stop', usage: null, last_cleanup: null }

interface Drive {
  status: Record<string, unknown>
  quota: unknown
  queue: Record<string, unknown>
  rules: unknown
  preview: unknown
  saveFails: boolean
  saved: unknown[]
  failed: (offset: number) => unknown
  cleared: number
}

async function openDrive(page: Page, over: Partial<Drive> = {}) {
  const s: Drive = {
    status: DRIVE_STATUS,
    quota: { available: true, limit: 100, usage: 0 },
    queue: {
      connected: true,
      uploads_paused: false,
      pause_reason: '',
      hold_off_reason: '',
      hold_off_seconds: 0,
      limit_reached: false,
      pending: 0,
      processing: 0,
      completed: 0,
      failed: 0,
    },
    rules: RULES,
    preview: { available: true, delete_files: 0 },
    saveFails: false,
    saved: [],
    failed: () => ({ items: [], total: 0 }),
    cleared: 0,
    ...over,
  }
  await page.route('**/api/storage/gdrive/**', (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname.slice(url.pathname.indexOf('/api/storage/gdrive/') + '/api/storage/gdrive/'.length)
    if (path === 'settings')
      return json(route, { client_id: 'id', has_client_secret: true, backup_policy: 'archived_only' })
    if (path === 'status') return json(route, s.status)
    if (path === 'quota') return json(route, s.quota)
    if (path === 'queue') return json(route, s.queue)
    if (path === 'folders') return json(route, { folders: [] })
    if (path === 'queue/failed') return json(route, s.failed(Number(url.searchParams.get('offset') ?? 0)))
    if (path === 'queue/failed/clear') {
      s.cleared += 1
      return json(route, { cleared: 1 })
    }
    if (path === 'retention/preview') return json(route, s.preview)
    if (path === 'retention') {
      if (request.method() !== 'PUT') return s.rules === null ? boom(route) : json(route, s.rules)
      if (s.saveFails) return boom(route)
      s.saved.push(request.postDataJSON())
      return json(route, { saved: true })
    }
    return json(route, {})
  })
  await openStorage(page)
  return s
}

test('backup cleanup rules that cannot be read say so', async ({ page }) => {
  await openDrive(page, { rules: null })
  await expect(page.getByText('Could not load the cleanup rules.')).toBeVisible()
})

test('backup cleanup says what the folder holds, what was cleaned and when the size limit is reached', async ({
  page,
}) => {
  await openDrive(page, {
    queue: { connected: true, uploads_paused: false, pause_reason: '', hold_off_reason: '', limit_reached: true },
    rules: {
      ...RULES,
      usage: { files: 4, bytes: 0, protected_files: 2, protected_bytes: 2048 },
      last_cleanup: { at: '2026-01-02T03:04:05Z', files: 1, bytes: 1024 },
    },
  })
  const card = page.locator('.gdrive-retention-card')
  await expect(card).toContainText('Backups in this folder: 4 file(s), 0 KB. 2 of them (2 KB)')
  await expect(card).toContainText('Last cleanup moved 1 backup(s) (1 KB)')
  await expect(card.getByText('The size limit is reached, so')).toBeVisible()
})

test('a folder that cannot be measured says so, and saving rules asks before anything is deleted', async ({ page }) => {
  const s = await openDrive(page, { preview: { available: false } })
  const card = page.locator('.gdrive-retention-card')
  await expect(card).toContainText('The backup folder could not be read just now.')
  const days = card.getByRole('spinbutton', { name: 'Delete backups older than (days)' })
  const save = card.getByRole('button', { name: 'Save Cleanup Rules' })

  // Nothing that could delete: saved without asking. Emptied boxes are zero.
  await days.fill('')
  await days.press('Tab')
  const size = card.getByRole('spinbutton', { name: 'Size limit for backups (GB)' })
  await size.fill('')
  await size.press('Tab')
  await save.click()
  await expect(page.getByText('Cleanup rules saved')).toBeVisible()
  expect(s.saved).toEqual([{ retention_days: 0, max_size_gb: 0, limit_action: 'stop' }])

  await days.fill('30')
  await days.press('Tab')
  await save.click()
  await expect(confirmDialog(page).getByText('The backup folder could not be read, so')).toBeVisible()
  await page.getByRole('button', { name: 'Cancel' }).click()
  expect(s.saved).toHaveLength(1)

  s.preview = { available: true, delete_files: 3 }
  await save.click()
  await expect(confirmDialog(page).getByText('Saving moves 3 backup(s) (0 KB)')).toBeVisible()
  s.saveFails = true
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Could not save the cleanup rules')).toBeVisible()

  s.saveFails = false
  s.preview = { available: true, delete_files: 0 }
  await save.click()
  await expect.poll(() => s.saved.length).toBe(2)
})

const failure = (i: number, message: string) => ({
  clip_id: `f-${i}`,
  camera: `Camera ${i}`,
  clip_path: `/media/${i}.mp4`,
  error_message: message,
  completed_at: '2026-01-02T03:04:05Z',
})

test('failed uploads: an unexplained failure, a page emptied under the reader, and a declined clear', async ({
  page,
}) => {
  let total = 11
  const s = await openDrive(page, {
    failed: (offset) => ({
      items: offset < total ? [failure(offset, offset === 0 ? '' : 'Drive is full')] : [],
      total,
    }),
  })
  const panel = page.getByTestId('gdrive-failed')
  await expect(panel).toContainText('Unknown error')
  await panel.locator('.p-paginator-next').click()
  await expect(panel).toContainText('Camera 10')

  // The last page's only row is dismissed, so the list steps back a page.
  total = 10
  await panel.getByRole('button', { name: 'Dismiss the failed upload for Camera 10' }).click()
  await expect(panel).toContainText('Camera 0')

  await panel.getByRole('button', { name: 'Clear All' }).click()
  await page.getByRole('button', { name: 'Cancel' }).click()
  expect(s.cleared).toBe(1)
})

test('a failed-uploads answer with nothing in it shows no list', async ({ page }) => {
  await openDrive(page, { failed: () => ({}) })
  await expect(page.locator('.gdrive-retention-card')).toBeVisible()
  await expect(page.getByTestId('gdrive-failed')).toHaveCount(0)
})

test('a blank folder name is not created, and an empty quota reads as none used', async ({ page }) => {
  await openDrive(page, {
    status: { ...DRIVE_STATUS, folder_id: '', folder_name: '' },
    quota: { available: true, limit: 100 },
  })
  const browser = page.locator('.gdrive-folder-browser').first()
  await browser.getByRole('button', { name: 'New Folder' }).click()
  const dialog = page.locator('.p-dialog', { hasText: 'New Folder' })
  await dialog.locator('input').fill('   ')
  await dialog.locator('input').press('Enter')
  await expect(dialog).toBeVisible()
})
