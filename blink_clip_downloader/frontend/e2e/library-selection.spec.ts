import { appApiUrl, test, expect } from './coverage-fixtures'

// Runs after library-filters.spec.ts and library-modal.spec.ts
// (alphabetically, and therefore chronologically given workers: 1): bulk
// star below mutates two distribution clips' starred state, which would
// throw off library-filters.spec.ts's exact "3 pre-starred" count if it
// ran first. status.spec.ts's own "Starred" stat is already documented as
// order-dependent for the same reason (library-modal.spec.ts stars one
// more elsewhere), so this adds to an already-flexible assertion, not a
// fixed one.
test.beforeEach(async ({ page }) => {
  await page.goto('/?tab=library')
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
})

test('sort order and date range selectors change which clips load', async ({ page }) => {
  await page.locator('#sort-order').click()
  await page.getByRole('option', { name: '⬇ Oldest' }).click()
  const firstIdOldest = await page.locator('.clip-card').first().getAttribute('data-id')

  await page.locator('#sort-order').click()
  await page.getByRole('option', { name: '⬆ Newest' }).click()
  const firstIdNewest = await page.locator('.clip-card').first().getAttribute('data-id')

  // The distribution clips span 0-11 hours old, so the oldest- and
  // newest-first views must disagree on which clip comes first.
  expect(firstIdOldest).not.toBe(firstIdNewest)

  await page.locator('#date-range').click()
  await page.getByRole('option', { name: 'Today' }).click()
  await expect(page.locator('.clip-card')).not.toHaveCount(0)
})

test('the Yesterday and This month date ranges both load without error', async ({ page }) => {
  // "Yesterday" is the only date-range option with both a since *and* an
  // until (a bounded single calendar day -- see untilDate() in
  // LibraryPage.vue); "This month" exercises a different sinceDate() branch
  // than "week" (the default). Deliberately not asserting a specific
  // resulting count for "Yesterday": whether any of the seeded 0-11-hour-old
  // distribution clips fall on yesterday's vs today's calendar date depends
  // on what wall-clock time the suite happens to run at, the same
  // timezone-dependent trap status.spec.ts's own "Today" counts are
  // documented to avoid -- this only proves the request round-trips
  // successfully, which is what exercises the branch either way.
  await page.locator('#date-range').click()
  await page.getByRole('option', { name: 'Yesterday' }).click()
  await expect(page.locator('#clip-grid .p-progress-spinner')).toHaveCount(0)
  await expect(page.getByText('Failed to load clips')).toHaveCount(0)

  await page.locator('#date-range').click()
  await page.getByRole('option', { name: 'This month' }).click()
  await expect(page.locator('.clip-card')).not.toHaveCount(0)
})

test('selecting a clip checkbox enters select mode and shows a live count', async ({ page }) => {
  await expect(page.locator('#bulk-bar')).toHaveCount(0)

  const first = page.locator('.clip-card[data-id="e2e-clip-002"]')
  await first.locator('.sel-check').click()
  await expect(page.locator('#bulk-bar')).toBeVisible()
  await expect(page.locator('#sel-count')).toHaveText('1 selected')
  await expect(first).toHaveClass(/selected/)

  const second = page.locator('.clip-card[data-id="e2e-clip-005"]')
  await second.locator('.sel-check').click()
  await expect(page.locator('#sel-count')).toHaveText('2 selected')

  // Unchecking goes back down, not just up.
  await first.locator('.sel-check').click()
  await expect(page.locator('#sel-count')).toHaveText('1 selected')

  await page.getByRole('button', { name: '✕ Cancel' }).click()
  await expect(page.locator('#bulk-bar')).toHaveCount(0)
  await expect(second).not.toHaveClass(/selected/)
})

test('Select all selects every currently loaded clip', async ({ page }) => {
  await page.getByRole('button', { name: 'Select', exact: true }).click()
  await expect(page.locator('#bulk-bar')).toBeVisible()
  await expect(page.locator('#sel-count')).toHaveText('0 selected')

  const total = await page.locator('.clip-card').count()
  await page.getByRole('button', { name: `Select all ${total}` }).click()
  await expect(page.locator('#sel-count')).toHaveText(`${total} selected`)
  await expect(page.locator('.clip-card.selected')).toHaveCount(total)

  await page.getByRole('button', { name: '✕ Cancel' }).click()
})

test('bulk action buttons are no-ops with nothing selected', async ({ page }) => {
  // None of BulkBar's own buttons are disabled based on count (only Select
  // all is conditionally rendered) -- each bulk* handler in LibraryPage.vue
  // guards itself instead (`if (!selectedIds.value.size) return`), reachable
  // by clicking straight through them right after entering select mode.
  await page.getByRole('button', { name: 'Select', exact: true }).click()
  await expect(page.locator('#sel-count')).toHaveText('0 selected')

  await page.getByRole('button', { name: '★ Star selected' }).click()
  await page.getByRole('button', { name: '☆ Unstar selected' }).click()
  await expect(page.getByRole('button', { name: '🏷 Tag selected' })).toBeDisabled()
  await page.getByRole('button', { name: '🗑 Delete selected' }).click()
  await page.getByRole('button', { name: '⬇ ZIP' }).click()
  await page.getByRole('button', { name: '🔬 Analyze selected' }).click()

  // Still in select mode with nothing selected and no confirm dialog/toast
  // from any of the above -- each one returned immediately.
  await expect(page.locator('#bulk-bar')).toBeVisible()
  await expect(page.locator('#sel-count')).toHaveText('0 selected')
  await expect(page.locator('.p-dialog')).toHaveCount(0)

  await page.getByRole('button', { name: '✕ Cancel' }).click()
})

test('bulk-starring selected clips shows a confirmation toast and star badges', async ({ page }) => {
  const first = page.locator('.clip-card[data-id="e2e-clip-002"]')
  const second = page.locator('.clip-card[data-id="e2e-clip-005"]')
  await first.locator('.sel-check').click()
  await second.locator('.sel-check').click()

  await page.getByRole('button', { name: '★ Star selected' }).click()
  await expect(page.getByText('Starred 2 clip(s)')).toBeVisible()

  // bulkStar() closes select mode and refetches — both clips now carry a
  // star badge in the plain (non-select-mode) grid.
  await expect(page.locator('#bulk-bar')).toHaveCount(0)
  await expect(first.locator('.star-badge')).toBeVisible()
  await expect(second.locator('.star-badge')).toBeVisible()
})

test('selected clips can be unstarred and tagged together', async ({ page }) => {
  // The two clips the bulk-star test above starred, so this puts them back.
  const ids = ['e2e-clip-002', 'e2e-clip-005']
  const cards = ids.map((id) => page.locator(`.clip-card[data-id="${id}"]`))
  for (const card of cards) await card.locator('.sel-check').click()
  await page.getByRole('button', { name: '☆ Unstar selected' }).click()
  await expect(page.getByText('Unstarred 2 clip(s)')).toBeVisible()
  for (const card of cards) await expect(card.locator('.star-badge')).toHaveCount(0)

  for (const card of cards) await card.locator('.sel-check').click()
  await page.getByRole('button', { name: '🏷 Tag selected' }).click()
  await page.getByLabel('Tag to add').fill('E2E Bulk')
  await page.getByRole('button', { name: 'Add tag' }).click()

  await expect(page.getByText('Tagged 2 clip(s)')).toBeVisible()
  await expect(page.locator('#bulk-bar')).toHaveCount(0)
  for (const id of ids) {
    const clip = await (await page.request.get(appApiUrl(`/api/clips/${id}`))).json()
    expect(clip.tags).toEqual(['e2e-bulk'])
    await page.request.put(appApiUrl(`/api/clips/${id}/tags`), { data: { tags: [] } })
  }
})

test('bulk ZIP export downloads the selected clips', async ({ page }) => {
  // e2e-biometrics-source specifically: _handle_export_zip only includes a
  // clip if its file_path exists on disk and 404s if none of the selection
  // does — true of every *distribution* clip (no real file backs them),
  // but this one is a real, ffmpeg-generated file (see
  // standalone_server.py), so this exercises the actual success path
  // (blob download), not just the "ZIP export failed" fallback toast.
  await page.locator('.clip-card[data-id="e2e-biometrics-source"]').locator('.sel-check').click()

  const downloadPromise = page.waitForEvent('download')
  await page.getByRole('button', { name: '⬇ ZIP' }).click()
  const download = await downloadPromise
  expect(download.suggestedFilename()).toBe('blink-clips.zip')
  await expect(page.getByText('Downloaded 1 clip(s) as ZIP')).toBeVisible()
})

test('a ZIP that cannot hold every selected clip says how many were left out, and why', async ({ page }) => {
  // One clip with a real file and one without, against the real server.
  await page.locator('.clip-card[data-id="e2e-biometrics-source"]').locator('.sel-check').click()
  await page.locator('.clip-card[data-id="e2e-clip-007"]').locator('.sel-check').click()

  const downloadPromise = page.waitForEvent('download')
  await page.getByRole('button', { name: '⬇ ZIP' }).click()
  const download = await downloadPromise
  await expect(
    page.getByText(
      'Downloaded 1 of 2 clip(s) as ZIP. Left out: 1 with no video file. See not-included.txt in the ZIP.',
    ),
  ).toBeVisible()

  const { readFileSync } = await import('node:fs')
  expect(readFileSync(await download.path()).includes(Buffer.from('not-included.txt'))).toBe(true)
})

test('bulk ZIP export reports failure when none of the selected clips have a file on disk', async ({ page }) => {
  await page.locator('.clip-card[data-id="e2e-clip-007"]').locator('.sel-check').click()
  await page.getByRole('button', { name: '⬇ ZIP' }).click()
  await expect(page.getByText('ZIP export failed')).toBeVisible()
})

test('bulk-analyzing selected clips runs a real analysis on each and reports how many completed', async ({ page }) => {
  // e2e-clip-008/009: distinct from every clip another spec file selects by
  // id (000/001 by library-modal.spec.ts and ai.spec.ts, 002/005 by the
  // bulk-star test above, 007 by the bulk-ZIP-failure test above, 003/004/006
  // pre-starred/tagged by standalone_server.py) — analyzing them can't
  // disturb any other test's exact-count assertion.
  const first = page.locator('.clip-card[data-id="e2e-clip-008"]')
  const second = page.locator('.clip-card[data-id="e2e-clip-009"]')
  await first.locator('.sel-check').click()
  await second.locator('.sel-check').click()

  await page.getByRole('button', { name: '🔬 Analyze selected' }).click()
  await expect(
    page.getByText('Analyze 2 clip(s) with AI? This uses real API tokens and may take a while.'),
  ).toBeVisible()
  await page.getByRole('button', { name: 'Confirm' }).click()

  // Neither clip has a real file on disk, so the backend stands in for their
  // frames and the provider's reply (e2e_fixtures.py's stand_in_analysis), as
  // for library-modal.spec.ts's AI panel test.
  await expect(page.getByText('Analyzed 2/2 clip(s)')).toBeVisible()
  await expect(page.locator('#bulk-bar')).toHaveCount(0)
})

test('declining the bulk delete or bulk analyze confirmation leaves the selection untouched', async ({ page }) => {
  // Any clip works here -- declining never mutates anything, so this
  // doesn't need one of the dedicated scratch/isolation clips the mutating
  // tests above and below use.
  const card = page.locator('.clip-card[data-id="e2e-clip-006"]')
  await card.locator('.sel-check').click()

  await page.getByRole('button', { name: '🗑 Delete selected' }).click()
  await expect(page.getByText('Delete 1 clip(s) permanently?')).toBeVisible()
  // exact: true -- BulkBar's own "✕ Cancel" button is still visible behind
  // the confirm dialog, and a non-exact match matches both.
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(page.getByText('Delete 1 clip(s) permanently?')).toHaveCount(0)
  await expect(card).toHaveClass(/selected/)
  await expect(page.locator('#bulk-bar')).toBeVisible()

  await page.getByRole('button', { name: '🔬 Analyze selected' }).click()
  await expect(
    page.getByText('Analyze 1 clip(s) with AI? This uses real API tokens and may take a while.'),
  ).toBeVisible()
  // exact: true -- BulkBar's own "✕ Cancel" button is still visible behind
  // the confirm dialog, and a non-exact match matches both.
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(page.getByText(/Analyze 1 clip\(s\) with AI/)).toHaveCount(0)
  await expect(card).toHaveClass(/selected/)
  await expect(page.locator('#bulk-bar')).toBeVisible()

  await page.getByRole('button', { name: '✕ Cancel' }).click()
})

test('bulk delete removes the selected clip after confirmation', async ({ page }) => {
  // e2e-scratch-delete: its own dedicated clip (standalone_server.py's
  // _DELETE_TEST_CLIP_ID) — deleting it can't shrink any other test's
  // exact-count assertion the way deleting a distribution or star/tag
  // scratch clip would.
  const card = page.locator('.clip-card[data-id="e2e-scratch-delete"]')
  await expect(card).toBeVisible()
  await card.locator('.sel-check').click()

  await page.getByRole('button', { name: '🗑 Delete selected' }).click()
  await expect(page.getByText('Delete 1 clip(s) permanently?')).toBeVisible()
  await page.getByRole('button', { name: 'Confirm' }).click()

  await expect(page.getByText('Deleted 1 clip(s)')).toBeVisible()
  await expect(page.locator('#bulk-bar')).toHaveCount(0)
  await expect(page.locator('.clip-card[data-id="e2e-scratch-delete"]')).toHaveCount(0)
})

test('the exported ZIP is a real, complete archive containing the clip', async ({ page }) => {
  // The test above proves a download happens; this proves the bytes are
  // actually a finished ZIP. The export is assembled in a worker thread and
  // streamed from a scratch file with an explicit Content-Length, so a
  // truncated stream or a wrong length is exactly the failure worth
  // catching — and it would still produce a plausible-looking download.
  await page.locator('.clip-card[data-id="e2e-biometrics-source"]').locator('.sel-check').click()

  const downloadPromise = page.waitForEvent('download')
  await page.getByRole('button', { name: '⬇ ZIP' }).click()
  const download = await downloadPromise
  const zipPath = await download.path()

  const { readFileSync } = await import('node:fs')
  const bytes = readFileSync(zipPath)

  // Local file header at the front, and — the part a truncated response
  // loses — the end-of-central-directory record at the back.
  expect(bytes.subarray(0, 4)).toEqual(Buffer.from([0x50, 0x4b, 0x03, 0x04]))
  expect(bytes.lastIndexOf(Buffer.from([0x50, 0x4b, 0x05, 0x06]))).toBeGreaterThan(0)
  expect(bytes.includes(Buffer.from('e2e-biometrics-source.mp4'))).toBe(true)
  expect(bytes.length).toBeGreaterThan(1000)
})
