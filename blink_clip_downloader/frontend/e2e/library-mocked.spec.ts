import { test, expect } from './coverage-fixtures'
import type { Page, Route } from '@playwright/test'

// The seeded library has fewer clips than one page, no archive and a settled
// stats block, so the paging, the "why is this empty" explanation and every
// failure path of the bulk actions never run against it. These tests put a
// scripted library behind the same endpoints the real server answers, which
// is the only way to reach a second page or a half-failed bulk action.

const PAGE_SIZE = 48

function clip(i: number, overrides: Record<string, unknown> = {}) {
  const id = `mock-clip-${String(i).padStart(3, '0')}`
  return {
    id,
    camera: i % 2 ? 'Mock Porch' : 'Mock Garage',
    file_path: `/media/${id}.mp4`,
    timestamp: new Date(Date.now() - i * 60_000).toISOString(),
    size_bytes: 1_500_000,
    duration: 12,
    source: 'motion',
    network_id: 1,
    starred: false,
    tags: [],
    downloaded_at: new Date(Date.now() - i * 60_000).toISOString(),
    archived: false,
    archive_path: '',
    gdrive_backed_up: false,
    gdrive_file_id: '',
    gdrive_uploaded_at: '',
    notified: false,
    face_recognized: false,
    ...overrides,
  }
}

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

interface Scripted {
  total: number
  /** Fail every list request after the first page. */
  failLater?: boolean
  stats?: Record<string, unknown>
  aiStatus?: Record<string, unknown>
  gdrive?: Record<string, unknown>
}

async function scriptLibrary(page: Page, opts: Scripted) {
  const all = Array.from({ length: opts.total }, (_, i) => clip(i))
  const stats = {
    connected: true,
    total_count: opts.total,
    today_count: opts.total,
    week_count: opts.total,
    starred_count: 0,
    recognized_count: 0,
    ...opts.stats,
  }
  await page.route('**/api/stats', (route) => json(route, stats))
  await page.route('**/api/cameras', (route) => json(route, []))
  await page.route('**/api/tags', (route) => json(route, []))
  await page.route('**/api/ai/status', (route) => json(route, opts.aiStatus ?? { enabled: true }))
  await page.route('**/api/gdrive/status', (route) => json(route, opts.gdrive ?? { connected: true }))
  await page.route(/\/api\/clips\?/, (route) => {
    const url = new URL(route.request().url())
    const offset = Number(url.searchParams.get('offset') ?? 0)
    if (opts.failLater && offset > 0) return route.fulfill({ status: 500, body: 'boom' })
    return json(route, all.slice(offset, offset + Number(url.searchParams.get('limit') ?? PAGE_SIZE)))
  })
  // Thumbnails are not what these tests are about.
  await page.route(/\/api\/clips\/[^/]+\/thumb/, (route) => route.fulfill({ status: 404, body: '' }))
  return all
}

test('Load more appends the next page and goes away once the last one is in', async ({ page }) => {
  await scriptLibrary(page, { total: PAGE_SIZE + 5 })
  await page.goto('/?tab=library')
  await expect(page.locator('.clip-card')).toHaveCount(PAGE_SIZE)

  await page.getByRole('button', { name: 'Load more…' }).click()
  await expect(page.locator('.clip-card')).toHaveCount(PAGE_SIZE + 5)
  await expect(page.getByRole('button', { name: 'Load more…' })).toHaveCount(0)
})

test('a failed Load more says so and keeps the page already on screen', async ({ page }) => {
  await scriptLibrary(page, { total: PAGE_SIZE + 5, failLater: true })
  await page.goto('/?tab=library')
  await expect(page.locator('.clip-card')).toHaveCount(PAGE_SIZE)

  await page.getByRole('button', { name: 'Load more…' }).click()
  await expect(page.getByText('Failed to load clips').last()).toBeVisible()
  await expect(page.locator('.clip-card')).toHaveCount(PAGE_SIZE)
})

test('a refresh keeps the clips Load more had already added', async ({ page }) => {
  await scriptLibrary(page, { total: PAGE_SIZE + 5 })
  await page.goto('/?tab=library')
  await page.getByRole('button', { name: 'Load more…' }).click()
  await expect(page.locator('.clip-card')).toHaveCount(PAGE_SIZE + 5)

  await page.locator('button[aria-label="Refresh library"]:visible').click()
  await expect(page.getByText('Library refreshed')).toBeVisible()
  await expect(page.locator('.clip-card')).toHaveCount(PAGE_SIZE + 5)
})

test('a library that fails to list says so instead of showing an empty grid', async ({ page }) => {
  await page.route('**/api/stats', (route) => json(route, { connected: true, total_count: 3 }))
  await page.route(/\/api\/clips\?/, (route) => route.fulfill({ status: 500, body: 'boom' }))
  await page.goto('/?tab=library')
  await expect(page.getByText('Failed to load clips').last()).toBeVisible()
})

test('an empty filtered grid says how many clips exist and how old the newest is', async ({ page }) => {
  await page.route('**/api/stats', (route) =>
    json(route, {
      connected: true,
      total_count: 120,
      archived_count: 30,
      newest_clip_at: '2026-01-02T03:04:05Z',
    }),
  )
  // Empty for the default week, populated once the Library has widened itself.
  await page.route(/\/api\/clips\?/, (route) =>
    json(route, new URL(route.request().url()).searchParams.has('since') ? [] : [clip(0)]),
  )
  await page.goto('/?tab=library')
  // The untouched default range widened itself, because the library is not empty.
  await expect(page.getByTestId('widened-notice')).toContainText('no clips from the last 7 days')

  // A range someone picked is theirs: it keeps the explanation instead.
  await page.locator('#date-range').click()
  await page.getByRole('option', { name: 'Today' }).click()
  await expect(page.getByText(/your library holds 150 clips/)).toBeVisible()
  await expect(page.getByText(/There are none today\./)).toBeVisible()
  await expect(page.getByText(/The newest one is from/)).toBeVisible()
})

test('an unreadable newest-clip date is left out of the explanation', async ({ page }) => {
  await page.route('**/api/stats', (route) =>
    json(route, { connected: true, total_count: 10, newest_clip_at: 'not a date' }),
  )
  await page.route(/\/api\/clips\?/, (route) => json(route, []))
  await page.goto('/?tab=library')
  await page.locator('#date-range').click()
  await page.getByRole('option', { name: 'Today' }).click()
  await expect(page.getByText(/your library holds 10 clips/)).toBeVisible()
  await expect(page.getByText(/The newest one is from/)).toHaveCount(0)
})

test('a status that carries no flags leaves AI and Drive actions off the bulk bar', async ({ page }) => {
  await scriptLibrary(page, { total: 3, aiStatus: {}, gdrive: {} })
  await page.goto('/?tab=library')
  await page.locator('.clip-card').first().locator('.sel-check').click()
  await expect(page.locator('#bulk-bar')).toBeVisible()
  await expect(page.getByRole('button', { name: /Analyze selected/ })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /Upload to Drive/ })).toHaveCount(0)
})

test('starring a selection reports the clips Blink could and could not star', async ({ page }) => {
  await scriptLibrary(page, { total: 4 })
  await page.route(/\/api\/clips\/[^/]+\/star/, (route) => {
    if (route.request().url().includes('mock-clip-001')) return route.fulfill({ status: 500, body: 'no' })
    return json(route, { id: 'x', starred: true })
  })
  await page.goto('/?tab=library')
  await page.locator('.clip-card').first().locator('.sel-check').click()
  await page.locator('.clip-card').nth(1).locator('.sel-check').click()
  await page.getByRole('button', { name: /Star selected/ }).click()
  // One toast at a time: the failure replaces the "Starred 1 clip(s)" one.
  await expect(page.getByText('Could not star 1 clip(s)').last()).toBeVisible()
})

test('starring a selection where every request fails only reports the failure', async ({ page }) => {
  await scriptLibrary(page, { total: 2 })
  await page.route(/\/api\/clips\/[^/]+\/star/, (route) => route.fulfill({ status: 500, body: 'no' }))
  await page.goto('/?tab=library')
  await page.locator('.clip-card').first().locator('.sel-check').click()
  await page.getByRole('button', { name: /Star selected/ }).click()
  await expect(page.getByText('Could not star 1 clip(s)').last()).toBeVisible()
  await expect(page.getByText(/^Starred \d+ clip/)).toHaveCount(0)
})

test('Select all, Cancel and an empty bulk action all leave the library as it was', async ({ page }) => {
  await scriptLibrary(page, { total: 3 })
  await page.goto('/?tab=library')
  await page.locator('.clip-card').first().locator('.sel-check').click()
  await page.getByRole('button', { name: /Select all 3/ }).click()
  await expect(page.locator('#sel-count')).toHaveText('3 selected')
  // Un-checking one clip drops it from the selection again.
  await page.locator('.clip-card').first().locator('.sel-check').click()
  await expect(page.locator('#sel-count')).toHaveText('2 selected')
  await page.getByRole('button', { name: /Cancel/ }).click()
  await expect(page.locator('#bulk-bar')).toHaveCount(0)
})

test('deleting a selection asks first, and a decline deletes nothing', async ({ page }) => {
  await scriptLibrary(page, { total: 3 })
  let deletes = 0
  await page.route('**/api/clips/bulk-delete', (route) => {
    deletes++
    const { ids } = route.request().postDataJSON() as { ids: string[] }
    return json(route, { deleted: ids, missing: [], failed: [], drive_failed: 0 })
  })
  await page.goto('/?tab=library')
  await page.locator('.clip-card').first().locator('.sel-check').click()
  await page.getByRole('button', { name: /Delete selected/ }).click()
  await expect(page.getByText('Delete 1 clip(s) permanently?')).toBeVisible()
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  expect(deletes).toBe(0)

  await page.getByRole('button', { name: /Delete selected/ }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Deleted 1 clip(s)')).toBeVisible()
  expect(deletes).toBe(1)
})

test('a delete that only partly works says so and keeps the rest selected', async ({ page }) => {
  const all = await scriptLibrary(page, { total: 5 })
  await page.route('**/api/clips/bulk-delete', (route) => {
    const { ids } = route.request().postDataJSON() as { ids: string[] }
    const deleted = ids.filter((id) => id !== 'mock-clip-002')
    // The library the page reloads no longer holds what was deleted.
    for (const id of deleted)
      all.splice(
        all.findIndex((c) => c.id === id),
        1,
      )
    return json(route, { deleted, missing: [], failed: [{ id: 'mock-clip-002', reason: 'file' }], drive_failed: 0 })
  })
  await page.goto('/?tab=library')
  await page.locator('.clip-card').first().locator('.sel-check').click()
  await page.getByRole('button', { name: /Select all 5/ }).click()
  await page.getByRole('button', { name: /Delete selected/ }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()

  await expect(
    page.getByText('Deleted 4 of 5 clip(s). 1 not deleted and still selected (the video file could not be removed)'),
  ).toBeVisible()
  await expect(page.locator('.clip-card')).toHaveCount(1)
  await expect(page.locator('#sel-count')).toHaveText('1 selected')
  await expect(page.locator('.clip-card[data-id="mock-clip-002"]')).toHaveClass(/selected/)
})

test('a ZIP export that fails says so, and one that works downloads the file', async ({ page }) => {
  await scriptLibrary(page, { total: 2 })
  let ok = false
  await page.route('**/api/clips/export-zip', (route) =>
    ok
      ? route.fulfill({ status: 200, contentType: 'application/zip', body: 'PK' })
      : route.fulfill({ status: 500, body: 'no' }),
  )
  await page.goto('/?tab=library')
  await page.locator('.clip-card').first().locator('.sel-check').click()
  await page.getByRole('button', { name: /ZIP/ }).click()
  await expect(page.getByText('ZIP export failed')).toBeVisible()

  ok = true
  await page.getByRole('button', { name: /ZIP/ }).click()
  await expect(page.getByText('Downloaded 1 clip(s) as ZIP')).toBeVisible()
})

test('analyzing a big selection is capped, and a clip that fails does not stop the rest', async ({ page }) => {
  await scriptLibrary(page, { total: 30 })
  const analysed: string[] = []
  await page.route(/\/api\/ai\/analyze\//, (route) => {
    const id = route.request().url().split('/').pop()!
    analysed.push(id)
    if (id === 'mock-clip-001') return route.fulfill({ status: 500, body: 'no' })
    return json(route, { is_suspicious: false })
  })
  await page.goto('/?tab=library')
  await page.locator('.clip-card').first().locator('.sel-check').click()
  await page.getByRole('button', { name: /Select all 30/ }).click()
  await page.getByRole('button', { name: /Analyze selected/ }).click()
  await expect(page.getByText(/Analyze the first 25 of 30 selected clips/)).toBeVisible()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Analyzed 24/25 clip(s)')).toBeVisible()
  expect(analysed).toHaveLength(25)
})

test('declining the analyze confirmation analyzes nothing', async ({ page }) => {
  await scriptLibrary(page, { total: 3 })
  let calls = 0
  await page.route(/\/api\/ai\/analyze\//, (route) => {
    calls++
    return json(route, {})
  })
  await page.goto('/?tab=library')
  await page.locator('.clip-card').first().locator('.sel-check').click()
  await page.getByRole('button', { name: /Analyze selected/ }).click()
  await expect(page.getByText('Analyze 1 clip(s) with AI?')).toBeVisible()
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  expect(calls).toBe(0)
})

test('Next on the last clip loaded reads the following page and carries on', async ({ page }) => {
  const all = await scriptLibrary(page, { total: PAGE_SIZE + 2 })
  await page.route(/\/api\/clips\/mock-clip-\d+$/, (route) => {
    const id = route.request().url().split('/').pop()!
    return json(
      route,
      all.find((c) => c.id === id),
    )
  })
  await page.route(/\/api\/clips\/[^/]+\/stream/, (route) => route.fulfill({ status: 404, body: '' }))
  await page.goto('/?tab=library')

  await page.locator(`.clip-card[data-id="mock-clip-0${PAGE_SIZE - 1}"]`).click()
  const modal = page.locator('.modal-bg.open')
  const next = page.waitForRequest((request) => request.url().includes(`offset=${PAGE_SIZE}`))
  await modal.getByTitle('Next (↓)').click()
  await next
  await expect(page.locator('.clip-card')).toHaveCount(PAGE_SIZE + 2)
  // Clip 48 is on the second page, and is a Garage one where 47 is a Porch one.
  await expect(modal.locator('.modal-title')).toContainText('Mock Garage')
})

test('the modal steps through the list and a deleted clip hands over to its neighbour', async ({ page }) => {
  const all = await scriptLibrary(page, { total: 3, stats: { starred_count: 1 } })
  await page.route(/\/api\/clips\/mock-clip-\d+$/, (route) => {
    const id = route.request().url().split('/').pop()!
    if (route.request().method() === 'DELETE') return json(route, { deleted: true, gdrive_deleted: null })
    return json(
      route,
      all.find((c) => c.id === id),
    )
  })
  await page.route(/\/api\/clips\/[^/]+\/star/, (route) => json(route, { id: 'x', starred: true }))
  await page.route(/\/api\/clips\/[^/]+\/stream/, (route) => route.fulfill({ status: 404, body: '' }))
  await page.goto('/?tab=library')

  await page.locator('.clip-card[data-id="mock-clip-000"]').click()
  const modal = page.locator('.modal-bg.open')
  await expect(modal.locator('.modal-title')).toContainText('Mock Garage')
  // Previous from the first clip stays where it is.
  await modal.getByTitle('Previous (↑)').click()
  await expect(modal.locator('.modal-title')).toContainText('Mock Garage')
  await modal.getByTitle('Next (↓)').click()
  await expect(modal.locator('.modal-title')).toContainText('Mock Porch')

  // Starring a clip moves the Starred stat; starring it again does not.
  await modal.getByRole('button', { name: /^[☆★] Star/ }).click()
  await expect(page.locator('.lib-stat', { hasText: 'Starred' }).locator('.lib-stat-value')).toHaveText('2')

  // Delete the middle clip: the modal moves on to the one that took its place.
  await modal.getByRole('button', { name: '🗑 Delete' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Clip deleted').last()).toBeVisible()
  await expect(modal.locator('.modal-title')).toContainText('Mock Garage')

  // The last clip in the list hands over to the one before it.
  await modal.getByRole('button', { name: '🗑 Delete' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.locator('.clip-card')).toHaveCount(1)
  await expect(modal.locator('.modal-title')).toContainText('Mock Garage')

  // And the only clip left closes the modal.
  await modal.getByRole('button', { name: '🗑 Delete' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.locator('.modal-bg.open')).toHaveCount(0)
})

test('a clip that cannot be deleted stays, with a failure toast', async ({ page }) => {
  const all = await scriptLibrary(page, { total: 2 })
  await page.route(/\/api\/clips\/mock-clip-\d+$/, (route) => {
    const id = route.request().url().split('/').pop()!
    if (route.request().method() === 'DELETE') return route.fulfill({ status: 500, body: 'no' })
    return json(
      route,
      all.find((c) => c.id === id),
    )
  })
  await page.route(/\/api\/clips\/[^/]+\/stream/, (route) => route.fulfill({ status: 404, body: '' }))
  await page.goto('/?tab=library')
  await page.locator('.clip-card').first().click()
  const modal = page.locator('.modal-bg.open')
  await modal.getByRole('button', { name: '🗑 Delete' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Failed to delete clip')).toBeVisible()
  await expect(page.locator('.clip-card')).toHaveCount(2)
})

test('the filter panel on a phone remembers whether it was opened', async ({ page }) => {
  await scriptLibrary(page, { total: 2 })
  await page.setViewportSize({ width: 390, height: 800 })
  await page.goto('/?tab=library')
  const header = page.locator('.lib-filters-mobile .p-panel-toggle-button')
  await header.click()
  await expect.poll(() => page.evaluate(() => localStorage.getItem('blink_lib_filters_collapsed'))).toBe('0')
  await header.click()
  await expect.poll(() => page.evaluate(() => localStorage.getItem('blink_lib_filters_collapsed'))).toBe('1')
})
