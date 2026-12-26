import { test, expect } from './coverage-fixtures'

// Exercises the Library tab's filters against real, seeded data from a
// real backend (scripts/standalone_server.py) — not mocked fetch, unlike
// LibraryPage.spec.ts's Vitest tests. Read-only: every per-camera/per-source
// assertion here targets the 12 "distribution" clips + the original 2
// "Test Scratch" clips seeded by that script, deliberately never mutated by
// any test (see library-modal.spec.ts, which uses its own separate scratch
// clips) — so those counts stay correct no matter what order specs run in.
// TOTAL_CLIPS is the one exception: it also includes standalone_server.py's
// _PENDING_ARCHIVE_CLIP_ID/_FAILED_UPLOAD_CLIP_ID/_BIOMETRICS_CLIP_ID/
// _DELETE_TEST_CLIP_ID (all four on Test Scratch, all archived=FALSE) —
// safe only because library-filters.spec.ts alphabetically (and therefore
// chronologically, given workers: 1) runs before both storage.spec.ts
// (which archives the first) and library-selection.spec.ts (whose
// bulk-delete test removes the last).
const TOTAL_CLIPS = 18
const CLIPS_PER_CAMERA = 4

test.beforeEach(async ({ page }) => {
  await page.goto('/?tab=library')
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
})

test('a backend that cannot list clips says so instead of showing an empty library', async ({ page }) => {
  // An empty grid and a failed request look identical otherwise, and the
  // Library is the tab someone lands on — "no clips yet" when the real
  // answer is "the request failed" is the wrong thing to conclude.
  // Matched by pathname so it hits only the list endpoint, not
  // /api/clips/<id> or /api/clips/<id>/stream.
  await page.route(
    (url) => url.pathname.endsWith('/api/clips'),
    (route) => route.fulfill({ status: 500, body: 'boom' }),
  )
  await page.reload()
  await expect(page.getByText('Failed to load clips')).toBeVisible()
})

test('loads with the seeded clips and per-camera counts in the sidebar @standalone', async ({ page }) => {
  await expect(page.locator('.app-nav-cam[data-camera="all"] .app-nav-cam-count')).toHaveText(String(TOTAL_CLIPS))
  for (const camera of ['Front Door', 'Backyard', 'Garage']) {
    await expect(page.locator(`.app-nav-cam[data-camera="${camera}"] .app-nav-cam-count`)).toHaveText(
      String(CLIPS_PER_CAMERA),
    )
  }
  await expect(page.locator('.clip-card')).toHaveCount(TOTAL_CLIPS)
})

test('clicking a camera filters the grid to just that camera, and "All Cameras" restores the rest @standalone', async ({
  page,
}) => {
  await page.locator('.app-nav-cam[data-camera="Garage"]').click()
  await expect(page.locator('.clip-card')).toHaveCount(CLIPS_PER_CAMERA)
  const cameras = await page.locator('.clip-card .clip-camera').allTextContents()
  expect(cameras.every((c) => c === 'Garage')).toBe(true)

  await page.locator('.app-nav-cam[data-camera="all"]').click()
  await expect(page.locator('.clip-card')).toHaveCount(TOTAL_CLIPS)
})

test('shows an error toast when the clip list fails to load @standalone', async ({ page }) => {
  // A camera-filter click (not the initial page load, which beforeEach
  // already completed against the real backend) triggers a fresh,
  // non-silent loadClips() call -- unlike the 60s auto-refresh/"Refresh
  // library" button, which both pass silent:true and never show this toast.
  let clipsShouldFail = true
  await page.route('**/api/clips*', (route) => {
    if (!clipsShouldFail) return route.fallback()
    return route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ error: 'mocked' }) })
  })

  await page.locator('.app-nav-cam[data-camera="Front Door"]').click()
  await expect(page.getByText('Failed to load clips')).toBeVisible()

  clipsShouldFail = false
  await page.locator('.app-nav-cam[data-camera="all"]').click()
  await expect(page.locator('.clip-card')).toHaveCount(TOTAL_CLIPS)
})

test('source filter shows only clips recorded from that source', async ({ page }) => {
  await page.locator('#source-filter').click()
  await page.getByRole('option', { name: 'Motion (PIR)' }).click()
  // 4 distribution clips seeded as pir + the 2 Test Scratch clips (also pir).
  await expect(page.locator('.clip-card')).toHaveCount(CLIPS_PER_CAMERA + 2)
})

test('starred filter shows only the pre-starred clips', async ({ page }) => {
  await page.locator('#lib-filter-starred').check()
  await expect(page.locator('.clip-card')).toHaveCount(3)
  await expect(page.locator('.clip-card .star-badge')).toHaveCount(3)
})

test('tag filter shows only clips carrying that tag', async ({ page }) => {
  await page.locator('#tag-filter').click()
  await page.getByRole('option', { name: 'delivery' }).click()
  await expect(page.locator('.clip-card')).toHaveCount(2)
  for (const pill of await page.locator('.clip-card .tag-pill').allTextContents()) {
    expect(pill).toBe('delivery')
  }
})

test('search filters by camera name', async ({ page }) => {
  await page.locator('#search').fill('Garage')
  await expect(page.locator('.clip-card')).toHaveCount(CLIPS_PER_CAMERA)
})

test('search for a nonexistent camera shows the empty state', async ({ page }) => {
  await page.locator('#search').fill('no-such-camera-exists')
  await expect(page.getByText('No clips found')).toBeVisible()
  await expect(page.locator('.clip-card')).toHaveCount(0)
})

test('search takes % and _ as ordinary characters, not wildcards', async ({ page }) => {
  // BCD-163: as a LIKE wildcard `_` matched any character and `%` matched
  // every clip. To the word search (BCD-180) `_` only separates two words.
  await page.locator('#search').fill('Fr_nt')
  await expect(page.getByText('No clips found')).toBeVisible()
  await page.locator('#search').fill('Front Door')
  await expect(page.locator('.clip-card')).toHaveCount(CLIPS_PER_CAMERA)
  await page.locator('#search').fill('%')
  await expect(page.getByText('No clips found')).toBeVisible()
  await expect(page.locator('.clip-card')).toHaveCount(0)
})

test('an empty result says the library still holds clips, and Clear all filters brings them back', async ({ page }) => {
  // BCD-61: a filter that matches nothing used to look exactly like lost
  // clips. The real backend supplies the library total and the newest clip's
  // date for the explanation.
  await page.locator('#search').fill('no-such-camera-exists')
  await expect(page.getByText('No clips found')).toBeVisible()
  // Not the exact total: the supervisor job's library holds more than the
  // standalone backend's seeded 18, and the number is not what is under test.
  await expect(page.getByText(/your library holds [\d,]+ clips/)).toBeVisible()
  await expect(page.getByText('The newest one is from')).toBeVisible()

  await page.getByRole('button', { name: 'Clear all filters' }).click()
  await expect(page.locator('#search')).toHaveValue('')
  await expect(page.locator('.clip-card').first()).toBeVisible()
})

test('notified and recognized filters narrow the grid, and Refresh library confirms @standalone', async ({ page }) => {
  // Nothing seeded has notified=TRUE or a recorded face match, so both
  // filters narrow to zero here — still a real, distinct query-param and
  // empty-state code path from the starred/tag filters above, not a no-op.
  await page.locator('#lib-filter-notified').check()
  await expect(page.locator('.clip-card')).toHaveCount(0)
  await page.locator('#lib-filter-notified').uncheck()
  await expect(page.locator('.clip-card')).toHaveCount(TOTAL_CLIPS)

  await page.locator('#lib-filter-recognized').check()
  await expect(page.locator('.clip-card')).toHaveCount(0)
  await page.locator('#lib-filter-recognized').uncheck()
  await expect(page.locator('.clip-card')).toHaveCount(TOTAL_CLIPS)

  await page.getByRole('button', { name: 'Refresh library' }).click()
  await expect(page.getByText('Library refreshed')).toBeVisible()
})

test('non-critical data (stats, cameras, tags, AI status, Google Drive status) failing to load degrades silently @standalone', async ({
  page,
}) => {
  // loadAll()'s other five loaders are each independently wrapped in a
  // try/catch that swallows the failure -- unlike loadClips()'s own
  // failure (tested above), none of these show a toast or otherwise
  // block the rest of the page from rendering; Refresh itself still
  // reports success since refreshLibrary() only awaits the combined
  // Promise.all(), which never rejects on account of these.
  for (const url of [
    '**/api/stats',
    '**/api/cameras',
    '**/api/tags',
    '**/api/ai/status',
    '**/api/storage/gdrive/status',
  ]) {
    await page.route(url, (route) =>
      route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ error: 'mocked' }) }),
    )
  }
  await page.getByRole('button', { name: 'Refresh library' }).click()
  await expect(page.getByText('Library refreshed')).toBeVisible()
  await expect(page.locator('.clip-card')).toHaveCount(TOTAL_CLIPS)
})

test('a malformed request is refused cleanly rather than erroring the page @standalone', async ({ page }) => {
  // Both of these used to reach PostgreSQL and come back as a bare 500: a
  // NUL byte is the one character its text type cannot hold, and an offset
  // larger than a bigint fails encoding rather than paging past the end.
  // The UI has no way to send either, but a proxy, a bookmark or a script
  // does, and a 500 is the wrong answer to a malformed URL.
  const nul = await page.evaluate(async () => {
    const res = await fetch('/api/clips?camera=%00')
    return { status: res.status, body: await res.text() }
  })
  expect(nul.status).toBe(400)
  expect(nul.body).toContain('null byte')

  const deep = await page.evaluate(async () => {
    const res = await fetch('/api/clips?offset=999999999999999999999999')
    return { status: res.status, body: await res.text() }
  })
  expect(deep.status).toBe(200)
  expect(JSON.parse(deep.body)).toEqual([])

  // And the page itself is untouched by either.
  await expect(page.locator('.clip-card').first()).toBeVisible()
})
