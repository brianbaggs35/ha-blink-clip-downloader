import type { Page, Route } from '@playwright/test'
import { test, expect } from './coverage-fixtures'

// storage.spec.ts and storage-archive-paging.spec.ts run the Archived Clips
// list on real and on long data. This scripts the add-on's answers for what
// those cannot reach: a list that fails, archiving that fails, a filter with
// no match, a clip backed up in Drive, the last clip of an archive, a clip the
// add-on will not delete, an archive deleted with and without a Drive backup,
// and a ZIP the library has no clips in.

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

const ZIP = '/share/archives/2025-06.zip'

function clip(i: number, over: Record<string, unknown> = {}) {
  return {
    id: `am-${i}`,
    camera: 'Front Door',
    file_path: `${ZIP}!/c${i}.mp4`,
    timestamp: '2025-06-01T09:00:00Z',
    size_bytes: 1000,
    duration: 10,
    source: 'archive',
    starred: false,
    tags: [],
    gdrive_backed_up: false,
    notified: false,
    face_recognized: false,
    ...over,
  }
}

interface Script {
  groups: unknown[] | 'fail'
  clips: unknown[]
  runNow: { status?: number; body?: unknown }
  deleteClip: { status?: number }
  deleteArchive: { status?: number; body?: unknown }
  requests: string[]
}

async function openStorage(page: Page, over: Partial<Script> = {}) {
  const s: Script = {
    groups: [{ archive_path: ZIP, clip_count: 2, total_size: 2000, latest_timestamp: '2025-06-01T09:00:00Z' }],
    clips: [clip(1), clip(2, { gdrive_backed_up: true, size_bytes: 0 })],
    runNow: { body: { archived: 3 } },
    deleteClip: {},
    deleteArchive: { body: { deleted: true, clips_deleted: 2, gdrive_deleted: 0 } },
    requests: [],
    ...over,
  }
  await page.route('**/api/storage/archives**', (route) =>
    s.groups === 'fail' ? route.fulfill({ status: 500, body: '' }) : json(route, s.groups),
  )
  await page.route('**/api/storage/archive-clips**', (route) => json(route, { items: s.clips, total: s.clips.length }))
  await page.route('**/api/storage/archive/run-now', (route) =>
    json(route, s.runNow.body ?? {}, s.runNow.status ?? 200),
  )
  await page.route(/\/api\/storage\/archive\?/, (route) => {
    const query = new URL(route.request().url()).searchParams
    const flag = query.get('unrecorded') ? ' unrecorded' : ''
    s.requests.push(`DELETE archive ${query.get('archive_path')}${flag}`)
    return s.deleteArchive.status
      ? route.fulfill({ status: s.deleteArchive.status, body: '' })
      : json(route, s.deleteArchive.body)
  })
  await page.route(/\/api\/clips\/am-\d+$/, (route) => {
    if (route.request().method() !== 'DELETE') return route.fallback()
    const id = route.request().url().split('/').pop()!
    s.requests.push(`DELETE clip ${id}`)
    if (s.deleteClip.status) return route.fulfill({ status: s.deleteClip.status, body: '' })
    s.clips = s.clips.filter((c) => (c as { id: string }).id !== id)
    return json(route, { deleted: true, gdrive_deleted: null })
  })
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="storage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="storage"]')
  return s
}

const section = (page: Page) => page.locator('.archived-clips-section')

test('a list that cannot be loaded says so, and an empty one says there are no archives yet', async ({ page }) => {
  await openStorage(page, { groups: 'fail' })
  await expect(section(page).getByText('Failed to load archived clips.')).toBeVisible()
})

test('no archives, and no archives matching a filter, are told apart', async ({ page }) => {
  await openStorage(page, { groups: [] })
  await expect(section(page).getByText('No archived clips yet.')).toBeVisible()
  await section(page).getByLabel('From date').fill('2025-01-01')
  await expect(section(page).getByText('No archives match these filters.')).toBeVisible()
  await section(page).getByRole('button', { name: 'Clear filters' }).click()
  await expect(section(page).getByText('No archived clips yet.')).toBeVisible()
})

test('Run Archiving Now reports what it archived and what it could not', async ({ page }) => {
  const s = await openStorage(page)
  await section(page).getByRole('button', { name: 'Run Archiving Now' }).click()
  await expect(page.getByText('Archived 3 clip(s)')).toBeVisible()
  s.runNow = { status: 500 }
  await section(page).getByRole('button', { name: 'Run Archiving Now' }).click()
  await expect(page.getByText('Could not run archiving')).toBeVisible()
})

test('an archive with no recorded path is labelled as unknown', async ({ page }) => {
  await openStorage(page, { groups: [{ archive_path: '', clip_count: 1, total_size: 10, latest_timestamp: '' }] })
  await expect(section(page).locator('.archive-name')).toHaveText('Unknown archive')
})

test('deleting a clip asks, says when Drive holds a copy, and a clip the add-on keeps is reported', async ({
  page,
}) => {
  const s = await openStorage(page)
  await section(page).locator('.archive-panel-header').click()
  const rows = section(page).locator('.archive-clips-table-wrap tbody tr[data-p-index]')
  await expect(rows).toHaveCount(2)

  // The second clip is backed up in Drive: the question says its backup goes too.
  await rows.nth(1).getByRole('button', { name: 'Delete' }).click()
  await expect(page.getByText('This also removes its Google Drive backup.')).toBeVisible()
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  expect(s.requests).toEqual([])

  s.deleteClip = { status: 500 }
  await rows.nth(0).getByRole('button', { name: 'Delete' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Could not delete clip')).toBeVisible()

  s.deleteClip = {}
  await rows.nth(0).getByRole('button', { name: 'Delete' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Clip deleted').last()).toBeVisible()
  await expect(section(page).locator('.archive-meta').first()).toContainText('1 clip ·')
})

test('deleting the last clip of an archive removes the archive from the list', async ({ page }) => {
  await openStorage(page, {
    groups: [{ archive_path: ZIP, clip_count: 1, total_size: 10, latest_timestamp: '2025-06-01T09:00:00Z' }],
    clips: [clip(1)],
  })
  await section(page).locator('.archive-panel-header').click()
  await section(page).getByRole('button', { name: 'Delete', exact: true }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Clip deleted').last()).toBeVisible()
  await expect(section(page).getByText('No archived clips yet.')).toBeVisible()
})

test('deleting a whole archive names the clips, reports Drive backups moved to trash, and can be declined or refused', async ({
  page,
}) => {
  const s = await openStorage(page, {
    groups: [{ archive_path: ZIP, clip_count: 1, total_size: 10, latest_timestamp: '2025-06-01T09:00:00Z' }],
    deleteArchive: { status: 500 },
  })
  await section(page).getByRole('button', { name: 'Delete archive' }).click()
  await expect(page.getByText(/removes all 1 clip in 2025-06\.zip/)).toBeVisible()
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  expect(s.requests).toEqual([])

  await section(page).getByRole('button', { name: 'Delete archive' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Could not delete archive')).toBeVisible()

  s.deleteArchive = { body: { deleted: true, clips_deleted: 1, gdrive_deleted: 2 } }
  await section(page).getByRole('button', { name: 'Delete archive' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText("Archive deleted — 2 Google Drive backup(s) moved to Drive's trash")).toBeVisible()
})

const UNRECORDED = [{ archive_path: ZIP, clip_count: 0, total_size: 2000, latest_timestamp: '' }]

test('a ZIP the library has no clips in is shown as such and can be deleted', async ({ page }) => {
  const s = await openStorage(page, { groups: UNRECORDED })
  const panel = page.locator('.archive-panel', { hasText: '2025-06.zip' })
  await expect(panel).toContainText('No clips in the library')
  await expect(panel).toContainText('It may still hold videos')
  await expect(panel.getByRole('button', { name: 'Toggle 2025-06.zip' })).toHaveCount(0)

  await panel.getByRole('button', { name: 'Delete archive' }).click()
  await expect(page.getByText('Any videos still inside it are deleted for good')).toBeVisible()
  await page.getByRole('button', { name: 'Confirm' }).click()

  await expect(page.locator('.archive-panel')).toHaveCount(0)
  expect(s.requests).toEqual([`DELETE archive ${ZIP} unrecorded`])
})

test('a ZIP the library has no clips in stays when the add-on refuses to delete it', async ({ page }) => {
  await openStorage(page, { groups: UNRECORDED, deleteArchive: { status: 404 } })
  await page.locator('.archive-panel').getByRole('button', { name: 'Delete archive' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()

  await expect(page.getByText('Could not delete archive')).toBeVisible()
  await expect(page.locator('.archive-panel')).toHaveCount(1)
})
