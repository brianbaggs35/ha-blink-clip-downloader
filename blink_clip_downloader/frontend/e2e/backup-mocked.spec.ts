import type { Page, Route } from '@playwright/test'
import { test, expect } from './coverage-fixtures'

// backup-create.spec.ts and restore-flow.spec.ts run a real backup and a real
// restore against the add-on. This scripts the add-on's answers, so that the
// page can be shown what that never produces on a healthy install: a preview
// that cannot be read, Drive in each of its states, a piece of the upload the
// proxy drops, a reply that is lost and a piece sent twice, a send that is
// cancelled half way, a restore the add-on no longer has the file for, and a
// report with a failed check.

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

const PREVIEW = {
  tables: [
    { name: 'clips', label: 'Clips', rows: 12, biometric: false },
    { name: 'face_enrollments', label: 'Enrolled faces', rows: 3, biometric: true },
    { name: 'empty', label: 'Empty table', rows: 0, biometric: false },
  ],
  files: [{ label: 'Settings', items: 2 }],
  clip_folder: '/media/blink',
  gdrive: { state: 'unavailable', folder: '' },
}

async function openBackup(page: Page, preview: unknown, status = 200) {
  await page.route('**/api/backup/preview', (route) =>
    status === 200 ? json(route, preview) : route.fulfill({ status, body: '' }),
  )
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="backup"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="backup"]')
}

const backupCard = (page: Page) => page.locator('.backup-card')

test('a preview that cannot be read says to reload', async ({ page }) => {
  await openBackup(page, null, 500)
  await expect(page.getByText('Could not read what a backup would hold.')).toBeVisible()
})

test('an install with nothing in it says there is nothing to back up, and offers no Drive and no faces switch', async ({
  page,
}) => {
  await openBackup(page, {
    ...PREVIEW,
    tables: [{ name: 'clips', label: 'Clips', rows: 0, biometric: false }],
    files: [],
  })
  await expect(backupCard(page).getByText('Nothing to back up yet.')).toBeVisible()
  await expect(backupCard(page).locator('.faces-option')).toHaveCount(0)
  await expect(backupCard(page).getByRole('button', { name: /Back up to Google Drive/ })).toHaveCount(0)
})

for (const [state, hint] of [
  ['not_connected', 'Connect Google Drive on the Storage tab'],
  ['no_folder', 'Choose a Google Drive folder on the Storage tab'],
] as const) {
  test(`Drive that is ${state} says what to do and cannot be used yet`, async ({ page }) => {
    await openBackup(page, { ...PREVIEW, gdrive: { state, folder: '' } })
    await expect(backupCard(page).locator('.drive-hint')).toContainText(hint)
    await expect(backupCard(page).getByRole('button', { name: /Back up to Google Drive/ })).toBeDisabled()
  })
}

test('switching faces off drops them from the list, and a Drive backup says where it went or why it did not', async ({
  page,
}) => {
  const state = { fail: true, bodies: [] as unknown[] }
  await page.route('**/api/backup/gdrive', (route) => {
    state.bodies.push(route.request().postDataJSON())
    return state.fail
      ? json(route, { error: 'Drive is full.' }, 507)
      : json(route, { name: 'b.zip', size_bytes: 2048, folder: 'Blink', file_id: 'f1' })
  })
  await openBackup(page, { ...PREVIEW, gdrive: { state: 'ready', folder: 'Blink' } })
  const card = backupCard(page)
  await expect(card.locator('.drive-hint')).toContainText('Saves into Blink')
  await expect(card.locator('[data-table="face_enrollments"]')).toBeVisible()
  await card.locator('#backup-include-faces').click()
  await expect(card.locator('[data-table="face_enrollments"]')).toHaveCount(0)
  await expect(card.locator('[data-table="empty"]')).toHaveCount(0)

  await card.getByRole('button', { name: /Back up to Google Drive/ }).click()
  await expect(card.locator('.backup-error')).toContainText('Drive is full.')
  state.fail = false
  await card.getByRole('button', { name: /Back up to Google Drive/ }).click()
  await expect(card.locator('.backup-done')).toContainText('Saved to Google Drive: Blink/b.zip')
  expect(state.bodies.at(-1)).toEqual({ include_faces: false })
})

test('a download with no file name from the server gets the default one, and a refused one says so', async ({
  page,
}) => {
  const state = { fail: false }
  await page.route('**/api/backup/create', (route) =>
    state.fail
      ? route.fulfill({ status: 500, body: '' })
      : route.fulfill({ status: 200, contentType: 'application/zip', body: 'PK-not-really' }),
  )
  await openBackup(page, PREVIEW)
  const card = backupCard(page)
  const download = page.waitForEvent('download')
  await card.getByRole('button', { name: 'Download backup' }).click()
  expect((await download).suggestedFilename()).toBe('blink-clips-backup.zip')
  await expect(card.locator('.backup-done')).toContainText('Downloaded blink-clips-backup.zip')

  state.fail = true
  await card.getByRole('button', { name: 'Download backup' }).click()
  await expect(card.locator('.backup-error')).toContainText('Could not create the backup.')
})

// ── Restoring ──────────────────────────────────────────────────────────

const SUMMARY = {
  upload_id: 'u1',
  created_at: '2026-01-01T00:00:00Z',
  addon_version: '6.2.5',
  clip_folder: '/media/blink',
  verified_parts: 3,
  tables: [{ name: 'clips', label: 'Clips', rows: 5, added: 4, skipped: 1, updated: 0 }],
  clips: { already_here: 1, same_file: 0, standins_replaced: 0, with_video: 0, without_video: 4 },
  files: [{ label: 'Settings', status: 'new', detail: '' }],
}

interface Plan {
  /** What each PUT answers, in order; the last repeats. */
  pieces: { status: number; body?: unknown }[]
  puts: string[]
  deletes: number
  inspect: { status: number; body?: unknown }
  restore: { status: number; body?: unknown }
  hold?: Promise<void>
}

async function restorePage(page: Page, plan: Partial<Plan> = {}) {
  const p: Plan = {
    pieces: [{ status: 200 }],
    puts: [],
    deletes: 0,
    inspect: { status: 200, body: SUMMARY },
    restore: { status: 200, body: {} },
    ...plan,
  }
  await page.route('**/api/backup/uploads', (route) => json(route, { upload_id: 'u1', chunk_bytes: 4 }))
  await page.route(/\/api\/backup\/uploads\/u1\?offset=/, async (route) => {
    const offset = Number(new URL(route.request().url()).searchParams.get('offset'))
    p.puts.push(`offset=${offset}`)
    if (p.hold) await p.hold
    const reply = p.pieces[Math.min(p.puts.length - 1, p.pieces.length - 1)]
    if (reply.status !== 200) return json(route, reply.body ?? {}, reply.status)
    return json(route, { received: Math.min(offset + 4, 10) })
  })
  await page.route('**/api/backup/uploads/u1/inspect', (route) => json(route, p.inspect.body ?? {}, p.inspect.status))
  await page.route('**/api/backup/uploads/u1/restore', (route) => json(route, p.restore.body ?? {}, p.restore.status))
  await page.route('**/api/backup/uploads/u1', (route) => {
    if (route.request().method() === 'DELETE') p.deletes++
    return json(route, { discarded: true })
  })
  await openBackup(page, PREVIEW)
  return p
}

const choose = (page: Page) =>
  page.locator('#page-backup input[type="file"]').setInputFiles({
    name: 'b.zip',
    mimeType: 'application/zip',
    buffer: Buffer.from('0123456789'),
  })

test('a piece the proxy drops is sent again, and the upload carries on', async ({ page }) => {
  const plan = await restorePage(page, { pieces: [{ status: 200 }, { status: 502 }, { status: 200 }] })
  await choose(page)
  await expect(page.locator('.restore-summary')).toBeVisible({ timeout: 15_000 })
  expect(plan.puts).toEqual(['offset=0', 'offset=4', 'offset=4', 'offset=8'])
})

test('a reply that was lost is not written twice: the add-on says where it has got to and the upload resumes there', async ({
  page,
}) => {
  const plan = await restorePage(page, { pieces: [{ status: 409, body: { received: 8 } }, { status: 200 }] })
  await choose(page)
  await expect(page.locator('.restore-summary')).toBeVisible({ timeout: 15_000 })
  expect(plan.puts).toEqual(['offset=0', 'offset=8'])
})

test('an out-of-order answer that says nothing usable ends the upload, and what was sent is discarded', async ({
  page,
}) => {
  for (const body of [{ received: 'eight' }, 'plain text']) {
    const plan = await restorePage(page, { pieces: [{ status: 409, body }] })
    await choose(page)
    await expect(page.locator('.restore-error')).toBeVisible({ timeout: 15_000 })
    expect(plan.deletes).toBeGreaterThan(0)
    await page.unrouteAll({ behavior: 'ignoreErrors' })
  }
})

test('a piece the add-on refuses is not retried', async ({ page }) => {
  const plan = await restorePage(page, { pieces: [{ status: 400, body: { error: 'Too big.' } }] })
  await choose(page)
  await expect(page.locator('.restore-error')).toContainText('Too big.')
  expect(plan.puts).toEqual(['offset=0'])
})

test('a piece that keeps failing is given up on after three tries', async ({ page }) => {
  const plan = await restorePage(page, { pieces: [{ status: 503, body: { error: 'Busy.' } }] })
  await choose(page)
  await expect(page.locator('.restore-error')).toContainText('Busy.', { timeout: 15_000 })
  expect(plan.puts).toEqual(['offset=0', 'offset=0', 'offset=0'])
})

test('a send can be cancelled half way, and says nothing about it', async ({ page }) => {
  let release!: () => void
  const hold = new Promise<void>((resolve) => (release = resolve))
  const plan = await restorePage(page, { hold })
  await choose(page)
  await expect(page.locator('.restore-progress')).toBeVisible()
  await page.locator('.restore-progress').getByRole('button', { name: 'Cancel' }).click()
  await expect(page.locator('.restore-choose')).toBeVisible()
  await expect(page.locator('.restore-error')).toHaveCount(0)
  expect(plan.deletes).toBeGreaterThan(0)
  release()
})

test('a restore that fails can be tried again, and one whose file the add-on has lost starts over', async ({
  page,
}) => {
  const plan = await restorePage(page, { restore: { status: 500, body: { error: 'Disk is full.' } } })
  await choose(page)
  await page.getByRole('button', { name: 'Restore this backup' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.locator('.restore-error')).toContainText('Disk is full.')
  await expect(page.getByRole('button', { name: 'Restore this backup' })).toBeVisible()

  plan.restore = { status: 404, body: { error: 'That upload is gone.' } }
  await page.getByRole('button', { name: 'Restore this backup' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.locator('.restore-error')).toContainText('That upload is gone.')
  await expect(page.locator('.restore-choose')).toBeVisible()
})

test('a restore with settings replaced says so, and a report with a failed check is not called verified', async ({
  page,
}) => {
  await restorePage(page, {
    inspect: {
      status: 200,
      body: {
        ...SUMMARY,
        clips: { already_here: 0, same_file: 0, standins_replaced: 0, with_video: 4, without_video: 0 },
        files: [
          { label: 'Settings', status: 'exists', detail: 'Already here' },
          { label: 'Pictures', status: 'merge', detail: '' },
          { label: 'Prompts', status: 'new', detail: '' },
        ],
      },
    },
    restore: {
      status: 200,
      body: {
        tables: [{ name: 'clips', label: 'Clips', rows: 5, added: 4, skipped: 1, updated: 0 }],
        clips: { already_here: 1, same_file: 2, standins_replaced: 1, with_video: 0, without_video: 4 },
        files: [
          { label: 'Settings', status: 'failed', detail: 'Read-only disk' },
          { label: 'Pictures', status: 'skipped', detail: '' },
          { label: 'Prompts', status: 'kept', detail: '' },
        ],
        checks: [
          { label: 'Every record accounted for', ok: true, detail: '' },
          { label: 'Files read back', ok: false, detail: '1 differs' },
        ],
        verified: false,
        restart_needed: true,
      },
    },
  })
  await choose(page)
  await page.locator('#restore-replace-settings').click()
  await page.getByRole('button', { name: 'Restore this backup' }).click()
  await expect(page.getByText(/apart from the settings and pictures you chose to replace/)).toBeVisible()
  await page.getByRole('button', { name: 'Confirm' }).click()
  const report = page.locator('.restore-report')
  await expect(report.getByText('a check below did not pass')).toBeVisible()
  await expect(report.getByText('— 1 differs')).toBeVisible()
  await expect(report.getByText('Read-only disk')).toBeVisible()
  await expect(report.getByText('Restart the add-on to use the restored settings')).toBeVisible()
  await page.getByRole('button', { name: 'Restore another backup' }).click()
  await expect(page.locator('.restore-choose')).toBeVisible()
})

test('leaving the tab with a checked file waiting discards it, and cancelling the review does too', async ({
  page,
}) => {
  const plan = await restorePage(page)
  await choose(page)
  await expect(page.locator('.restore-summary')).toBeVisible()
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(page.locator('.restore-choose')).toBeVisible()
  const afterCancel = plan.deletes
  expect(afterCancel).toBeGreaterThan(0)

  await choose(page)
  await expect(page.locator('.restore-summary')).toBeVisible()
  await page.locator('.app-nav-tab[data-tab="library"]').click()
  await expect.poll(() => plan.deletes).toBeGreaterThan(afterCancel)
})
