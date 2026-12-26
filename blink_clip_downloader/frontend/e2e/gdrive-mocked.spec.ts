import type { Page, Route } from '@playwright/test'
import { test, expect } from './coverage-fixtures'

// mocked-integrations.spec.ts shows Drive connected and working, paused, and
// asking to sign in again. This scripts the rest of what the connection card
// and the folder browser are told: a status that cannot be read, sign-in in
// each of its outcomes, a connected account with no folder, storage with and
// without a limit, a queue holding itself back, and every call Google or the
// add-on can refuse.

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

interface Fail {
  [key: string]: boolean
}

interface Script {
  settings: Record<string, unknown>
  status: Record<string, unknown>
  quota: unknown
  queue: unknown
  connect: Record<string, unknown>
  connectStatus: Record<string, unknown> | 'fail'
  folders: Record<string, { id: string; name: string; modified_time: string }[]>
  fail: Fail
  calls: string[]
}

const STATUS = {
  configured: true,
  connected: true,
  needs_reauthorization: false,
  account_email: 'me@example.com',
  folder_id: 'f1',
  folder_name: 'Blink',
  uploads_paused: false,
  pause_reason: '',
}

const QUEUE = {
  connected: true,
  uploads_paused: false,
  pause_reason: '',
  hold_off_reason: '',
  hold_off_seconds: 0,
  pending: 1,
  processing: 2,
  completed: 3,
  failed: 0,
}

async function openDrive(page: Page, over: Partial<Script> = {}) {
  const s: Script = {
    settings: { client_id: 'id.apps.googleusercontent.com', has_client_secret: true, backup_policy: 'archived_only' },
    status: STATUS,
    quota: { available: true, limit: 1000, usage: 250 },
    queue: QUEUE,
    connect: { phase: 'pending', user_code: 'ABCD-EFGH', verification_url: 'https://example.com/device' },
    connectStatus: { phase: 'idle' },
    folders: {
      root: [
        { id: 'a', name: 'Alpha', modified_time: '2026-01-02T00:00:00Z' },
        { id: 'b', name: 'Beta', modified_time: '' },
      ],
      a: [],
    },
    fail: {},
    calls: [],
    ...over,
  }
  const route = (name: string, pattern: string | RegExp, handler: (r: Route) => unknown) =>
    page.route(pattern, (r) => {
      s.calls.push(`${r.request().method()} ${name}`)
      if (s.fail[name]) return r.fulfill({ status: 500, body: '' })
      return handler(r)
    })
  await route('settings', '**/api/storage/gdrive/settings', (r) =>
    r.request().method() === 'PUT' ? json(r, { saved: true }) : json(r, s.settings),
  )
  await route('status', '**/api/storage/gdrive/status', (r) => json(r, s.status))
  await route('quota', '**/api/storage/gdrive/quota', (r) => json(r, s.quota))
  await route('queue', '**/api/storage/gdrive/queue', (r) => json(r, s.queue))
  await route('failed', /\/api\/storage\/gdrive\/queue\/failed/, (r) => json(r, { items: [], total: 0 }))
  await route('connect', '**/api/storage/gdrive/connect', (r) => json(r, s.connect))
  await route('connect-status', '**/api/storage/gdrive/connect-status', (r) =>
    s.connectStatus === 'fail' ? r.fulfill({ status: 500, body: '' }) : json(r, s.connectStatus),
  )
  await route('disconnect', '**/api/storage/gdrive/disconnect', (r) => json(r, { disconnected: true }))
  await route('pause', '**/api/storage/gdrive/pause', (r) => json(r, { paused: true }))
  await route('backup-now', '**/api/storage/gdrive/backup-now', (r) => json(r, { enqueued: 4 }))
  await route('folder', '**/api/storage/gdrive/folder', (r) => json(r, { saved: true }))
  await route('folders', /\/api\/storage\/gdrive\/folders/, (r) => {
    if (r.request().method() === 'POST') return json(r, { id: 'new', name: 'x', modified_time: '' })
    const parent = new URL(r.request().url()).searchParams.get('parent_id') ?? 'root'
    return json(r, { folders: s.folders[parent] ?? [] })
  })
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="storage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="storage"]')
  return s
}

const conn = (page: Page) => page.locator('.gdrive-connection-card')

test('a status that cannot be read says so', async ({ page }) => {
  await openDrive(page, { fail: { status: true } })
  await expect(page.getByText('Failed to load Google Drive status')).toBeVisible()
})

test('without a client id and secret, the connection card says to set them first, and saving them can fail', async ({
  page,
}) => {
  const s = await openDrive(page, {
    settings: { client_id: '', has_client_secret: false, backup_policy: 'archived_only' },
  })
  await expect(conn(page).getByText('Set a Google OAuth Client ID and Secret above')).toBeVisible()
  await page.locator('#gdrive-client-id').fill('  new-id  ')
  await page.locator('#gdrive-client-secret-input').fill('  secret ')
  await page.locator('#gdrive-backup-policy').click()
  await page.getByRole('option', { name: /All clips/ }).click()
  s.fail.settings = true
  await page.getByRole('button', { name: 'Save Setup' }).click()
  await expect(page.getByText('Could not save Google Drive settings')).toBeVisible()
  s.fail.settings = false
  await page.getByRole('button', { name: 'Save Setup' }).click()
  await expect(page.getByText('Google Drive settings saved')).toBeVisible()
  // Saved with only the id: the secret is left alone.
  await page.locator('#gdrive-client-secret-input').fill('')
  await page.getByRole('button', { name: 'Save Setup' }).click()
  await expect(page.getByText('Google Drive settings saved').last()).toBeVisible()
})

test('a sign-in that Google turns down says why, an expired code says so, and a refused start says so', async ({
  page,
}) => {
  const s = await openDrive(page, {
    status: { ...STATUS, connected: false, folder_id: '', folder_name: '', needs_reauthorization: true },
    connectStatus: { phase: 'error', message: 'Access denied.' },
  })
  // Nothing remembered about a folder, so the notice does not name one.
  await expect(conn(page).getByText("Google stopped accepting this add-on's saved sign-in")).toBeVisible()
  await expect(conn(page)).not.toContainText('is remembered')

  s.fail.connect = true
  await conn(page).getByRole('button', { name: 'Reconnect Google Drive' }).click()
  await expect(page.getByText('Could not start Google Drive sign-in')).toBeVisible()
  s.fail.connect = false

  s.connect = { phase: 'error', message: 'Access denied.' }
  await conn(page).getByRole('button', { name: 'Reconnect Google Drive' }).click()
  await expect(conn(page).getByText('Access denied.')).toBeVisible()
  s.connect = { phase: 'error' }
  await conn(page).getByRole('button', { name: 'Reconnect Google Drive' }).click()
  await expect(conn(page).getByText('Sign-in failed.')).toBeVisible()
  s.connect = { phase: 'expired' }
  await conn(page).getByRole('button', { name: 'Reconnect Google Drive' }).click()
  await expect(conn(page).getByText('Sign-in code expired — try again.')).toBeVisible()
})

test('a sign-in under way when the page opens is picked up, survives a dropped poll, and ends when Google accepts it', async ({
  page,
}) => {
  const s = await openDrive(page, {
    status: { ...STATUS, connected: false, folder_id: '', folder_name: '' },
    connectStatus: { phase: 'pending', user_code: 'WXYZ-1234', verification_url: 'https://example.com/device' },
  })
  await expect(conn(page).getByText('WXYZ-1234')).toBeVisible()
  s.connectStatus = 'fail'
  await page.waitForTimeout(3500)
  await expect(conn(page).getByText('WXYZ-1234')).toBeVisible()
  s.connectStatus = { phase: 'connected', account_email: 'me@example.com' }
  s.status = STATUS
  await expect(page.getByText('Connected to Google Drive')).toBeVisible({ timeout: 10_000 })
})

test('a connected account with no folder browses Drive, can make a folder, and says when it cannot', async ({
  page,
}) => {
  const s = await openDrive(page, { status: { ...STATUS, folder_id: '', folder_name: '' } })
  const browser = conn(page).locator('.gdrive-folder-browser')
  await expect(browser.getByText('Alpha')).toBeVisible()
  await expect(browser.getByText('Beta')).toBeVisible()
  await browser.getByRole('button', { name: /Alpha/ }).click()
  await expect(browser.getByText('No subfolders here yet')).toBeVisible()
  await browser.locator('.p-breadcrumb').getByText('My Drive').click()
  await expect(browser.getByText('Beta')).toBeVisible()

  // A blank name does nothing; a refused create says so; a good one reports.
  await browser.getByRole('button', { name: 'New Folder' }).click()
  const dialog = page.locator('.p-dialog', { hasText: 'New Folder' })
  await expect(dialog.getByRole('button', { name: /Create/ })).toBeDisabled()
  await dialog.locator('input').fill('Clips')
  s.fail.folders = true
  await dialog.getByRole('button', { name: /Create/ }).click()
  await expect(page.getByText('Could not create folder')).toBeVisible()
  s.fail.folders = false
  await dialog.getByRole('button', { name: /Create/ }).click()
  await expect(page.getByText('Created folder "Clips"')).toBeVisible()

  // A folder that cannot be saved is reported.
  s.fail.folders = false
  s.fail.folder = true
  await conn(page).getByRole('button', { name: 'Use This Folder' }).click()
  await expect(page.getByText('Could not select that folder')).toBeVisible()
})

test('a folder list that cannot be read says so', async ({ page }) => {
  await openDrive(page, { status: { ...STATUS, folder_id: '', folder_name: '' }, fail: { folders: true } })
  await expect(conn(page).getByText('Could not load Google Drive folders.')).toBeVisible()
})

test('storage with no limit, and none reported, say so; a queue that holds itself back says when it resumes', async ({
  page,
}) => {
  const s = await openDrive(page, {
    quota: { available: true, limit: null, usage: 5 },
    queue: { ...QUEUE, hold_off_reason: 'Google is limiting requests', hold_off_seconds: 90 },
  })
  await expect(conn(page).getByText('Drive Storage')).toBeVisible()
  await expect(conn(page).getByText('Unlimited storage')).toBeVisible()
  await expect(
    conn(page).getByText('Google is limiting requests — uploads resume automatically in about 2 minute(s)'),
  ).toBeVisible()
  await expect(conn(page).getByText('Backup queue: 1 pending, 2 uploading, 3 completed, 0 failed.')).toBeVisible()

  s.quota = { available: false }
  s.fail.queue = true
  await conn(page).getByRole('button', { name: 'Refresh' }).click()
  await expect(page.getByText('Google Drive refreshed')).toBeVisible()
  await expect(conn(page).getByText('Backup queue:')).toHaveCount(0)
  await expect(conn(page).getByText('Drive Storage')).toHaveCount(0)

  s.fail.status = true
  await conn(page).getByRole('button', { name: 'Refresh' }).click()
  await expect(page.getByText('Could not refresh Google Drive')).toBeVisible()
})

test('quota that cannot be read is left out; pausing, backing up and disconnecting can each be refused', async ({
  page,
}) => {
  const s = await openDrive(page, { fail: { quota: true } })
  await expect(conn(page).getByText('Drive Storage')).toHaveCount(0)

  s.fail.pause = true
  await conn(page).getByRole('button', { name: 'Pause Uploads' }).click()
  await expect(page.getByText('Could not change the upload state')).toBeVisible()

  s.fail['backup-now'] = true
  await conn(page).getByRole('button', { name: 'Back Up Existing Clips Now' }).click()
  await expect(page.getByText('Could not start backup')).toBeVisible()
  s.fail['backup-now'] = false
  await conn(page).getByRole('button', { name: 'Back Up Existing Clips Now' }).click()
  await expect(page.getByText('Queued 4 clip(s) for backup')).toBeVisible()

  await conn(page).getByRole('button', { name: 'Disconnect' }).click()
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  expect(s.calls).not.toContain('POST disconnect')
  s.fail.disconnect = true
  await conn(page).getByRole('button', { name: 'Disconnect' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Could not disconnect')).toBeVisible()
  s.fail.disconnect = false
  s.status = { ...STATUS, connected: false, folder_id: '', folder_name: '' }
  await conn(page).getByRole('button', { name: 'Disconnect' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Disconnected from Google Drive')).toBeVisible()
  await expect(conn(page).getByRole('button', { name: 'Connect Google Drive' })).toBeVisible()
})

test('a folder can be changed from the dialog', async ({ page }) => {
  const s = await openDrive(page)
  await conn(page).getByRole('button', { name: 'Change Folder' }).click()
  const dialog = page.locator('.p-dialog', { hasText: 'Change Backup Folder' })
  await dialog.getByRole('button', { name: 'Select' }).first().click()
  await expect(page.getByText('Backup folder set to "Alpha"')).toBeVisible()
  expect(s.calls).toContain('PUT folder')
})
