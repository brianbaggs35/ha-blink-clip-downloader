import { execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import type { Page } from '@playwright/test'
import { test, expect } from './coverage-fixtures'

// Exercises the clip modal against real, seeded data. Mutating tests
// (star/tag) use the two "Test Scratch" camera clips seeded by
// scripts/standalone_server.py specifically for this — never the
// "distribution" clips library-filters.spec.ts's counts depend on.
test.beforeEach(async ({ page }) => {
  await page.goto('/?tab=library')
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
})

// HelpOverlay/PromptOverlay/TwoFAOverlay/ConfirmDialog all share the same
// .modal-bg/.modal-title/.modal-close class names as ClipModal (see
// ../src/App.vue) — an unscoped `page.locator('.modal-close')` etc.
// matches all of them at once and throws Playwright's strict-mode
// violation, even though only ClipModal is ever actually open here.
function openModal(page: Page) {
  return page.locator('.modal-bg.open')
}

test('a clip that is still loading stands in for itself rather than opening blank', async ({ page }) => {
  // It used to open as an unsized black strip with no title and no
  // metadata, then shove everything below it down once the request landed.
  await page.route('**/api/clips/*', async (route) => {
    if (/\/api\/clips\/[^/?]+(\?|$)/.test(route.request().url())) {
      await new Promise((resolve) => setTimeout(resolve, 1500))
    }
    await route.continue()
  })

  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  const modal = openModal(page)
  // The clip's own thumbnail stands in for the first frame...
  await expect(modal.locator('.video-poster img')).toHaveAttribute('src', /e2e-clip-000\/thumb/)
  await expect(modal.locator('.video-wrap')).toHaveClass(/video-wrap-loading/)
  // ...and the metadata grid keeps all six of its rows as placeholders, so
  // the actions below it are already where they will stay.
  await expect(modal.locator('.meta-grid .skel')).toHaveCount(6)
  // ...because the video area is already held at the box a real clip
  // settles into — 16:9, capped at 62vh — rather than being the ~150px
  // unsized strip an untouched <video> element renders as before Video.js
  // takes it over. (The seeded clips are placeholder bytes with no
  // thumbnail on disk, so what this one settles into *afterwards* is the
  // download fallback rather than a picture; the end-to-end "nothing
  // moved" measurement was done by hand against a real 16:9 clip.)
  const box = (await modal.locator('.video-wrap').boundingBox())!
  expect(box.height).toBeGreaterThan(400)
  expect(box.height).toBeLessThanOrEqual((box.width * 9) / 16 + 1)

  await expect(modal.locator('.meta-grid')).toContainText('pir')
  await expect(modal.locator('.meta-grid .skel')).toHaveCount(0)
  await expect(modal.locator('.video-poster')).toHaveCount(0)
})

test('opening a clip shows its real seeded metadata', async ({ page }) => {
  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  const modal = openModal(page)
  await expect(modal.locator('.modal-title')).toContainText('Front Door')
  const metaGrid = modal.locator('.meta-grid')
  await expect(metaGrid).toContainText('pir')
  await expect(metaGrid).toContainText('8s')
})

test('starring a clip from the modal updates the grid immediately and survives a reload', async ({ page }) => {
  const card = page.locator('.clip-card[data-id="e2e-scratch-star"]')
  await expect(card.locator('.star-badge')).toHaveCount(0)

  await card.click()
  const modal = openModal(page)
  // Anchored: the player's own "Start casting" button also contains "Star".
  const starBtn = modal.getByRole('button', { name: /^[☆★] Star/ })
  await expect(starBtn).toHaveText('☆ Star')
  await starBtn.click()
  await expect(starBtn).toHaveText('★ Starred')

  await modal.locator('.modal-close').click()
  // LibraryPage.vue's onStarred() patches the in-memory clip in place, so
  // this is expected to appear without a reload — unlike tags, see below.
  await expect(card.locator('.star-badge')).toBeVisible()

  await page.reload()
  await expect(page.locator('.clip-card[data-id="e2e-scratch-star"] .star-badge')).toBeVisible()
})

test('adding a tag from the modal persists and is visible on the card after reload', async ({ page }) => {
  await page.locator('.clip-card[data-id="e2e-scratch-tag"]').click()
  const modal = openModal(page)
  await modal.locator('#clip-tag-input').fill('e2e-added-tag')
  await modal.locator('#clip-tag-input').press('Enter')
  await expect(modal.locator('.tag-item', { hasText: 'e2e-added-tag' })).toBeVisible()

  await modal.locator('.modal-close').click()
  // Unlike starring, ClipModal doesn't emit a tags-updated event, so the
  // grid's in-memory clip list isn't patched in place — only a reload
  // (a real refetch) picks up the new tag. Documents actual behavior, not
  // an assumption.
  await page.reload()
  await expect(page.locator('.clip-card[data-id="e2e-scratch-tag"] .tag-pill')).toHaveText('e2e-added-tag')
})

// The four tests below all reuse e2e-scratch-tag like the "adding a tag"
// test above, but each adds/removes its own uniquely-named tag rather than
// touching "e2e-added-tag" -- self-contained regardless of what order these
// tests (or the one above) happen to run in.

test('adding the same tag twice does not duplicate it', async ({ page }) => {
  await page.locator('.clip-card[data-id="e2e-scratch-tag"]').click()
  const modal = openModal(page)
  const input = modal.locator('#clip-tag-input')

  await input.fill('e2e-dup-test')
  await input.press('Enter')
  await input.fill('e2e-dup-test')
  await input.press('Enter')

  await expect(modal.locator('.tag-item', { hasText: 'e2e-dup-test' })).toHaveCount(1)
})

test('tag text is normalized to lowercase, hyphenated, alphanumeric', async ({ page }) => {
  await page.locator('.clip-card[data-id="e2e-scratch-tag"]').click()
  const modal = openModal(page)
  const input = modal.locator('#clip-tag-input')

  await input.fill('E2E Normalize Test!')
  await input.press('Enter')

  await expect(modal.locator('.tag-item', { hasText: 'e2e-normalize-test' })).toBeVisible()
  await expect(modal.locator('.tag-item', { hasText: 'E2E Normalize Test!' })).toHaveCount(0)
})

test('removing a tag asks for confirmation, and declining leaves it', async ({ page }) => {
  await page.locator('.clip-card[data-id="e2e-scratch-tag"]').click()
  const modal = openModal(page)
  const input = modal.locator('#clip-tag-input')
  await input.fill('e2e-remove-test')
  await input.press('Enter')
  const tag = modal.locator('.tag-item', { hasText: 'e2e-remove-test' })
  await expect(tag).toBeVisible()

  await tag.locator('.rm').click()
  await expect(page.getByText('Remove tag "e2e-remove-test" from this clip?')).toBeVisible()
  await page.getByRole('button', { name: 'Cancel' }).click()
  await expect(tag).toBeVisible()

  await tag.locator('.rm').click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(modal.locator('.tag-item', { hasText: 'e2e-remove-test' })).toHaveCount(0)
})

test('Escape blurs the tag input instead of closing the modal', async ({ page }) => {
  await page.locator('.clip-card[data-id="e2e-scratch-tag"]').click()
  const modal = openModal(page)
  const input = modal.locator('#clip-tag-input')
  await input.click()
  await expect(input).toBeFocused()

  await page.keyboard.press('Escape')
  await expect(input).not.toBeFocused()
  await expect(modal).toBeVisible()
})

test('playback shortcut keys are suppressed while the tag input is focused', async ({ page }) => {
  await page.locator('.clip-card[data-id="e2e-clip-003"]').click()
  const modal = openModal(page)
  const input = modal.locator('#clip-tag-input')
  await input.click()
  await expect(input).toBeFocused()

  // 'l' would normally toggle Loop and show a toast -- typing it into the
  // tag input must do neither (onKeydown's isTextInput guard).
  await page.keyboard.type('l')
  await expect(page.getByText('Loop ON')).toHaveCount(0)
  await expect(input).toHaveValue('l')
  await input.fill('')
})

test('playback keyboard shortcuts control the player: play/pause, seek, mute, and fullscreen', async ({ page }) => {
  await page.locator('.clip-card[data-id="e2e-clip-003"]').click()
  const modal = openModal(page)
  await expect(modal).toBeVisible()

  // None of these should close the modal or throw -- the player survives
  // the whole sequence either way, whether or not the (fileless) clip ever
  // actually loads enough to seek/mute for real.
  await page.keyboard.press(' ')
  await page.keyboard.press('ArrowRight')
  await page.keyboard.press('ArrowLeft')
  await page.keyboard.press('m')
  await expect(modal).toBeVisible()

  // Whether requestFullscreen() actually succeeds or rejects in this
  // sandboxed/headless browser isn't something to assert on either way --
  // just that the F handler runs and the modal survives it.
  await page.keyboard.press('f')
  await expect(modal).toBeVisible()
})

test('declining the delete confirmation keeps the clip', async ({ page }) => {
  await page.locator('.clip-card[data-id="e2e-clip-003"]').click()
  const modal = openModal(page)
  await modal.getByRole('button', { name: '🗑 Delete' }).click()
  await expect(page.getByText('Delete this clip permanently?')).toBeVisible()
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(page.getByText('Delete this clip permanently?')).toHaveCount(0)
  await expect(modal).toBeVisible()

  await modal.locator('.modal-close').click()
  await expect(page.locator('.clip-card[data-id="e2e-clip-003"]')).toBeVisible()
})

test('playback and clip navigation are inert while a confirmation dialog is open', async ({ page }) => {
  // The document-level shortcut handler fired regardless of what was on
  // top of the modal, so ArrowDown swapped the clip out from under a
  // "Delete this clip permanently?" prompt that named the previous one —
  // and answering Yes then deleted whichever clip had taken its place.
  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  const modal = openModal(page)
  await expect(modal.locator('.modal-title')).toContainText('Front Door')

  await modal.getByRole('button', { name: '🗑 Delete' }).click()
  await expect(page.getByText('Delete this clip permanently?')).toBeVisible()

  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('ArrowUp')
  await expect(modal.locator('.modal-title')).toContainText('Front Door')
  await expect(page.getByText('Delete this clip permanently?')).toBeVisible()

  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(modal.locator('.modal-title')).toContainText('Front Door')
  await expect(page.locator('.clip-card[data-id="e2e-clip-000"]')).toBeVisible()
})

test("a tag's remove control is a real button, reachable and operable by keyboard", async ({ page }) => {
  // It used to be a <span> with a click handler: visible, and completely
  // unreachable without a mouse.
  await page.locator('.clip-card[data-id="e2e-scratch-tag"]').click()
  const modal = openModal(page)
  const input = modal.locator('#clip-tag-input')
  await input.fill('e2e-kbd-remove')
  await input.press('Enter')
  const tag = modal.locator('.tag-item', { hasText: 'e2e-kbd-remove' })
  await expect(tag).toBeVisible()

  const remove = tag.getByRole('button', { name: 'Remove tag e2e-kbd-remove' })
  await remove.focus()
  await expect(remove).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page.getByText('Remove tag "e2e-kbd-remove" from this clip?')).toBeVisible()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(modal.locator('.tag-item', { hasText: 'e2e-kbd-remove' })).toHaveCount(0)
})

test('a clip card opens from the keyboard, not only from a mouse click', async ({ page }) => {
  // The card body is a real <button>, so Enter and Space are the browser's
  // own activation behaviour rather than hand-rolled key handlers — which
  // is exactly why this is asserted here, in a real browser, and not in
  // jsdom (which never synthesizes the click a key press causes).
  const opener = page.locator('.clip-card[data-id="e2e-clip-001"] .clip-open')
  await opener.focus()
  await expect(opener).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(openModal(page)).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(openModal(page)).toHaveCount(0)

  // Space works too, and must not also scroll the grid out from under it.
  await opener.focus()
  await page.keyboard.press(' ')
  await expect(openModal(page)).toBeVisible()
})

test('Escape closes the modal', async ({ page }) => {
  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  await expect(openModal(page)).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(openModal(page)).toHaveCount(0)
})

test('the close button closes the modal', async ({ page }) => {
  await page.locator('.clip-card[data-id="e2e-clip-001"]').click()
  const modal = openModal(page)
  await expect(modal).toBeVisible()
  await modal.locator('.modal-close').click()
  await expect(openModal(page)).toHaveCount(0)
})

test('theater mode toggles a class on the modal and its own label', async ({ page }) => {
  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  const modal = openModal(page)
  // Located by its stable title attribute, not its name/text — the button's
  // own accessible name flips between "Theater"/"Normal" on every click, so
  // a locator bound to one of those text values stops matching as soon as
  // it changes.
  const theaterBtn = modal.locator('button[title="Theater mode"]')
  await expect(modal.locator('.modal')).not.toHaveClass(/theater/)
  await expect(theaterBtn).toHaveText(/Theater/)

  await theaterBtn.click()
  await expect(modal.locator('.modal')).toHaveClass(/theater/)
  await expect(theaterBtn).toHaveText(/Normal/)

  await theaterBtn.click()
  await expect(modal.locator('.modal')).not.toHaveClass(/theater/)
  await expect(theaterBtn).toHaveText(/Theater/)
})

test('auto-play and loop checkboxes toggle independently', async ({ page }) => {
  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  const modal = openModal(page)
  const autoplay = modal.getByLabel('Auto-play next clip')
  const loop = modal.getByLabel('Loop')
  await expect(autoplay).not.toBeChecked()
  await expect(loop).not.toBeChecked()

  await autoplay.check()
  await expect(autoplay).toBeChecked()
  await expect(loop).not.toBeChecked()

  await loop.check()
  await expect(loop).toBeChecked()
  await expect(autoplay).toBeChecked()
})

test('the L keyboard shortcut toggles loop with its own confirmation toast', async ({ page }) => {
  // A genuinely different code path from the Loop checkbox above —
  // onKeydown's 'l' case is the only place that shows the "Loop ON"/
  // "Loop OFF" toast; ticking the checkbox directly doesn't.
  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  const modal = openModal(page)
  const loop = modal.getByLabel('Loop')
  await expect(loop).not.toBeChecked()

  await page.keyboard.press('l')
  await expect(page.getByText('Loop ON')).toBeVisible()
  await expect(loop).toBeChecked()

  await page.keyboard.press('l')
  await expect(page.getByText('Loop OFF')).toBeVisible()
  await expect(loop).not.toBeChecked()
})

test('prev/next nav buttons and arrow keys move between clips in the same sort order as the grid @standalone', async ({
  page,
}) => {
  // e2e-clip-000 (0h ago) and e2e-clip-001 (1h ago) are adjacent under the
  // default "newest first" sort — real, seeded ordering, not a mock.
  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  const modal = openModal(page)
  await expect(modal.locator('.modal-title')).toContainText('Front Door')

  await modal.locator('.vid-nav-btn[title^="Next"]').click()
  await expect(modal.locator('.modal-title')).toContainText('Backyard')

  await modal.locator('.vid-nav-btn[title^="Previous"]').click()
  await expect(modal.locator('.modal-title')).toContainText('Front Door')

  await page.keyboard.press('ArrowDown')
  await expect(modal.locator('.modal-title')).toContainText('Backyard')
  await page.keyboard.press('ArrowUp')
  await expect(modal.locator('.modal-title')).toContainText('Front Door')
})

test('the download link and video-unavailable fallback point at the real clip stream @standalone', async ({ page }) => {
  // None of the seeded distribution clips have a real file on disk (only a
  // dedicated archiving-test clip does — see standalone_server.py), so
  // the player reliably hits its error path here, exercising the fallback UI
  // instead of just the happy path — a real, not-uncommon-in-production
  // case per ClipModal.vue's own videoError comment, not an artificial
  // test-only scenario. The thumbnail 404s for the same reason, which is also
  // what happens in production when a clip's file is gone: the fallback must
  // still hold its own area, with the message and the link in it, rather than
  // collapse to nothing (BCD-107).
  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  const modal = openModal(page)
  await expect(modal.locator('.video-fallback')).toContainText("isn't available")
  await expect(modal.locator('.video-fallback')).toBeVisible()
  await expect(modal.locator('.video-fallback-msg')).toBeVisible()

  // Exact match: the fallback panel's own "Download instead" link also
  // matches a loose /Download/ pattern.
  const downloadLink = modal.getByRole('link', { name: '⬇ Download', exact: true })
  await expect(downloadLink).toHaveAttribute('href', '/api/clips/e2e-clip-000/stream')
  const instead = modal.getByRole('link', { name: '⬇ Download instead' })
  await expect(instead).toBeVisible()
  await expect(instead).toHaveAttribute('href', '/api/clips/e2e-clip-000/stream')
})

test('the unavailable-video message is not clipped, on a desktop window or a phone, with no thumbnail', async ({
  page,
}) => {
  for (const viewport of [
    { width: 1280, height: 720 },
    { width: 360, height: 700 },
  ]) {
    await page.setViewportSize(viewport)
    await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
    const modal = openModal(page)
    const fallback = modal.locator('.video-fallback')
    await expect(fallback).toBeVisible()
    // The modal scales in over a fraction of a second, which would skew the measurements.
    await modal.locator('.modal').evaluate((el) => Promise.all(el.getAnimations().map((a) => a.finished)))
    const area = (await fallback.boundingBox())!
    // The area is the player's: 16:9, capped at 62% of the window's height, not a zero-height strip.
    expect(Math.abs(area.height - Math.min((area.width * 9) / 16, viewport.height * 0.62))).toBeLessThan(2)
    // The message and the link are inside it, whole.
    for (const part of [
      modal.locator('.video-fallback-msg p'),
      modal.getByRole('link', { name: '⬇ Download instead' }),
    ]) {
      const box = (await part.boundingBox())!
      expect(box.x).toBeGreaterThanOrEqual(area.x - 1)
      expect(box.x + box.width).toBeLessThanOrEqual(area.x + area.width + 1)
      expect(box.y).toBeGreaterThanOrEqual(area.y - 1)
      expect(box.y + box.height).toBeLessThanOrEqual(area.y + area.height + 1)
    }
    await page.keyboard.press('Escape')
    await expect(modal).toHaveCount(0)
  }
})

test('copying the file path shows a confirmation toast', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  const modal = openModal(page)
  await modal.getByRole('button', { name: 'Path' }).click()
  await expect(page.getByText('File path copied')).toBeVisible()
})

test('expanding the AI panel and clicking Analyze Now shows a real analysis result', async ({ page }) => {
  // This clip has no real file on disk, so the backend stands in for its frame
  // and the provider's reply (see e2e_fixtures.py's stand_in_analysis); the
  // rest of the analyze_clip code path is real.
  // e2e-clip-001, not -000: ai.spec.ts's "Test Analysis" test always
  // analyzes the single most-recent clip (e2e-clip-000, 0h old) — using a
  // different clip here avoids depending on cross-file run order for which
  // one is "not analyzed yet" when this test starts.
  await page.locator('.clip-card[data-id="e2e-clip-001"]').click()
  const modal = openModal(page)
  await modal.locator('.ai-panel-hdr').click()
  await expect(modal.getByText('Not analyzed yet')).toBeVisible()

  await modal.getByRole('button', { name: 'Analyze Now' }).click()
  await expect(modal.getByText('E2E stand-in analysis: nothing suspicious.')).toBeVisible()
  await expect(modal.locator('.ai-badge-clean')).toHaveText('✓ Clear')

  await modal.getByRole('button', { name: 'Full response' }).click()
  await expect(modal.getByRole('button', { name: 'Hide response' })).toBeVisible()

  await modal.getByRole('button', { name: '↺ Re-analyze' }).click()
  await expect(page.getByText('AI analysis complete')).toBeVisible()
  await expect(modal.locator('.ai-badge-clean')).toHaveText('✓ Clear')

  await modal.getByRole('button', { name: '👍 Correct' }).click()
  await expect(page.getByText('Feedback recorded — thanks!')).toBeVisible()
  await expect(modal.getByText('👍 Marked correct')).toBeVisible()

  await modal.getByRole('button', { name: 'Clear', exact: true }).click()
  await expect(page.getByText('Feedback cleared')).toBeVisible()
  await expect(modal.getByText('Was this verdict correct?')).toBeVisible()

  await modal.getByRole('button', { name: '👎 Incorrect' }).click()
  await modal.locator('#clip-ai-feedback-note').fill('e2e: actually a delivery')
  await modal.locator('label', { hasText: 'flagged suspicious' }).locator('input[type="checkbox"]').check()
  await modal.getByRole('button', { name: 'Submit' }).click()
  await expect(page.getByText('Feedback recorded — thanks!').last()).toBeVisible()
  await expect(modal.getByText('👎 Marked incorrect')).toBeVisible()
  await expect(modal.getByText('"e2e: actually a delivery"')).toBeVisible()

  // biometrics.spec.ts (runs before this file alphabetically) leaves
  // exactly two enrolled people (Alex E2E, Jordan E2E — Casey E2E was
  // renamed then removed there), so more than one name on file means this
  // shows the picker rather than auto-submitting against a lone name.
  await modal.getByRole('button', { name: 'Report a missed face match' }).click()
  await expect(modal.locator('#clip-ai-face-report-name')).toBeVisible()
  await modal.locator('#clip-ai-face-report-name').click()
  await page.getByRole('option', { name: 'Alex E2E' }).click()
  await modal.getByRole('button', { name: 'Submit report' }).click()
  await expect(page.getByText('Thanks, reported — visible on the Biometrics activity card')).toBeVisible()
  await expect(modal.getByText('✓ Reported — thanks')).toBeVisible()
})

test('Analyze Now on a clip that cannot be read says why and records no verdict', async ({ page }) => {
  // The real frame extraction, against a clip with no video on disk. Nothing is
  // stored, so this leaves the clip as every other spec expects it.
  await page.locator('.clip-card[data-id="e2e-clip-002"]').click()
  const modal = openModal(page)
  await modal.locator('.ai-panel-hdr').click()
  await modal.getByRole('button', { name: 'Analyze Now' }).click()
  await expect(page.getByText(/Analysis failed: No frames could be extracted.*missing/)).toBeVisible()
  await expect(modal.getByText('Not analyzed yet')).toBeVisible()
  await expect(modal.locator('.ai-badge-clean')).toHaveCount(0)
})

test('shows an error when the AI analysis result fails to load', async ({ page }) => {
  await page.route('**/api/ai/results/*', (route) =>
    route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ error: 'mocked' }) }),
  )
  await page.locator('.clip-card[data-id="e2e-clip-002"]').click()
  const modal = openModal(page)
  await modal.locator('.ai-panel-hdr').click()
  await expect(modal.getByText('Failed to load analysis')).toBeVisible()
})

test('shows a compact object-detection chip summary when the backend reports detections', async ({ page }) => {
  // The seeded e2e clips have no real video file on disk, and the vision
  // pipeline (with its heavy, not-installed-here torch/ultralytics stack) is
  // not attached, so no analysis here ever detects anything. Mocking the
  // /api/ai/results response instead follows the same "mock the API
  // layer, not the application" approach live-view.spec.ts and
  // mocked-integrations.spec.ts use for equally hard-to-reach real state,
  // and is enough to prove ClipAiPanel's own rendering of the
  // detected_objects field media_server/ now returns.
  await page.route('**/api/ai/results/e2e-clip-004', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        clip_id: 'e2e-clip-004',
        camera: 'Front Door',
        model: 'test-model',
        response_text: '',
        is_suspicious: false,
        confidence: 0.2,
        summary: 'A person walks by.',
        frame_count: 3,
        analysis_duration: 1.0,
        analyzed_at: '2024-06-01T09:00:00+00:00',
        tokens_prompt: 0,
        tokens_completion: 0,
        anomaly_score: 0,
        escalation_model: '',
        escalation_tokens_prompt: 0,
        escalation_tokens_completion: 0,
        escalation_provider: '',
        face_bypass_applied: false,
        face_bypass_names: '',
        detected_objects: [
          { label: 'person', count: 2, max_confidence: 0.91 },
          { label: 'car', count: 1, max_confidence: 0.8 },
        ],
      }),
    }),
  )
  await page.locator('.clip-card[data-id="e2e-clip-004"]').click()
  const modal = openModal(page)
  await modal.locator('.ai-panel-hdr').click()
  const chips = modal.locator('.detection-chip')
  await expect(chips).toHaveCount(2)
  await expect(chips.nth(0)).toContainText('2')
  await expect(chips.nth(1)).toContainText('1')
})

test('the feedback form can be cancelled, submitted without the correction checkbox, and changed afterward', async ({
  page,
}) => {
  await page.locator('.clip-card[data-id="e2e-clip-010"]').click()
  const modal = openModal(page)
  await modal.locator('.ai-panel-hdr').click()
  await expect(modal.getByText('Not analyzed yet')).toBeVisible()
  await modal.getByRole('button', { name: 'Analyze Now' }).click()
  await expect(page.getByText('AI analysis complete')).toBeVisible()

  await modal.getByRole('button', { name: '👎 Incorrect' }).click()
  await modal.getByRole('button', { name: 'Cancel' }).click()
  await expect(modal.locator('#clip-ai-feedback-note')).toHaveCount(0)
  await expect(modal.getByText('Was this verdict correct?')).toBeVisible()

  // Leaves the correction checkbox unchecked this time -- corrected_suspicious
  // stays undefined instead of flipping the clip's verdict.
  await modal.getByRole('button', { name: '👎 Incorrect' }).click()
  await modal.getByRole('button', { name: 'Submit' }).click()
  await expect(page.getByText('Feedback recorded — thanks!')).toBeVisible()
  await expect(modal.getByText('👎 Marked incorrect')).toBeVisible()

  await modal.getByRole('button', { name: 'Change' }).click()
  await expect(modal.getByText('Was this verdict correct?')).toBeVisible()
})

test('a single enrolled person auto-submits a missed-match report without showing the picker, and the picker can be cancelled or fail to submit', async ({
  page,
}) => {
  await page.locator('.clip-card[data-id="e2e-clip-011"]').click()
  const modal = openModal(page)
  await modal.locator('.ai-panel-hdr').click()
  await modal.getByRole('button', { name: 'Analyze Now' }).click()
  await expect(page.getByText('AI analysis complete')).toBeVisible()

  // biometrics.spec.ts leaves two enrolled people, so the real (unmocked)
  // picker shows first -- cancelling it should leave no report submitted.
  await modal.getByRole('button', { name: 'Report a missed face match' }).click()
  await expect(modal.locator('#clip-ai-face-report-name')).toBeVisible()
  await modal.getByRole('button', { name: 'Cancel' }).click()
  await expect(modal.locator('#clip-ai-face-report-name')).toHaveCount(0)

  await page.route('**/api/ai/faces/feedback/*', (route) =>
    route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ error: 'mocked' }) }),
  )
  await modal.getByRole('button', { name: 'Report a missed face match' }).click()
  await modal.locator('#clip-ai-face-report-name').click()
  await page.getByRole('option', { name: 'Alex E2E' }).click()
  await modal.getByRole('button', { name: 'Submit report' }).click()
  await expect(page.getByText('Failed to save the report')).toBeVisible()
  await expect(modal.getByText('✓ Reported — thanks')).toHaveCount(0)

  // Now with only one enrolled person on file: startFaceReport() auto-
  // submits directly (report a *different* clip so faceReportSubmitted
  // from the failed attempt above doesn't already hide the report buttons).
  await page.unroute('**/api/ai/faces/feedback/*')
  await page.route('**/api/ai/faces', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ faces: [{ name: 'Solo E2E', approved: true }] }),
    }),
  )
  await modal.locator('.modal-close').click()
  await page.locator('.clip-card[data-id="e2e-clip-009"]').click()
  const modal2 = openModal(page)
  await modal2.locator('.ai-panel-hdr').click()
  await modal2.getByRole('button', { name: 'Analyze Now' }).click()
  await expect(page.getByText('AI analysis complete').last()).toBeVisible()

  await modal2.getByRole('button', { name: 'Report a missed face match' }).click()
  await expect(modal2.locator('#clip-ai-face-report-name')).toHaveCount(0)
  await expect(page.getByText('Thanks, reported — visible on the Biometrics activity card')).toBeVisible()
  await expect(modal2.getByText('✓ Reported — thanks')).toBeVisible()
})

test('shows an error toast when deleting a clip from the modal fails, and keeps the clip', async ({ page }) => {
  // The DELETE call is mocked to fail, so nothing is actually removed --
  // safe to use any seeded clip, including a "distribution" one whose
  // exact count other spec files depend on (library-filters.spec.ts).
  await page.route('**/api/clips/e2e-clip-002', (route) => {
    if (route.request().method() !== 'DELETE') return route.fallback()
    return route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ error: 'mocked' }) })
  })

  await page.locator('.clip-card[data-id="e2e-clip-002"]').click()
  const modal = openModal(page)
  await modal.getByRole('button', { name: '🗑 Delete' }).click()
  await expect(page.getByText('Delete this clip permanently?')).toBeVisible()
  await page.getByRole('button', { name: 'Confirm' }).click()

  await expect(page.getByText('Failed to delete clip')).toBeVisible()
  await expect(modal).toBeVisible()
  await expect(page.locator('.clip-card[data-id="e2e-clip-002"]')).toHaveCount(1)
})

test("the Boxes toggle draws the detector's own boxes over the video", async ({ page }) => {
  // Real end to end: standalone_server.py seeds detected_objects rows in the
  // detector's own pixel space, /api/ai/detections normalizes them back to
  // 0-1 fractions (get_detected_object_boxes), and ClipDetectionOverlay
  // draws them. Uses the one seeded clip with a *real* video file, because
  // the overlay is deliberately not rendered once the player reports an
  // error — a placeholder-bytes clip would prove nothing.
  await page.locator('.clip-card[data-id="e2e-biometrics-source"]').click()
  const modal = openModal(page)

  // Off until asked for: a decoration nobody switched on must not cost a
  // request, let alone paint over the video.
  await expect(modal.locator('[data-testid="detection-overlay"]')).toHaveCount(0)

  // Pinned to the first sampled frame so the assertions below don't race
  // playback: boxes belong to the window around their own timestamp, so a
  // playing clip would scroll them in and out from under the test.
  await page.evaluate(() => {
    document.querySelectorAll('video').forEach((video) => {
      video.pause()
      video.currentTime = 0
    })
  })

  await modal.getByRole('button', { name: '⬚ Boxes' }).click()
  const overlay = modal.locator('[data-testid="detection-overlay"]')
  await expect(overlay).toBeVisible()
  await expect(overlay.locator('.detection-box')).toHaveCount(2)
  await expect(overlay.locator('.detection-person')).toHaveCount(1)
  await expect(overlay.locator('.detection-vehicle')).toHaveCount(1)
  await expect(modal.locator('.detection-label', { hasText: 'person' })).toBeVisible()

  // Seeded person box is (64,72)-(160,288) of a 640x360 frame, so the
  // rendered rect must be exactly that fraction of the 0-100 viewBox — the
  // one thing a wrong frame_width/height division would silently break.
  await expect(overlay.locator('.detection-person')).toHaveAttribute('x', '10')
  await expect(overlay.locator('.detection-person')).toHaveAttribute('width', '15')

  // ...and the attributes being right is not the same as the box landing
  // in the right place. An <svg> is a replaced element, so `inset: 0` on
  // its own left it sized by the viewBox's 1:1 intrinsic ratio — as tall as
  // the player is wide — which drew every box stretched and shoved down the
  // frame while the labels, laid out as a plain block, stayed correct. Only
  // rendered geometry catches that, so assert the two layers agree.
  const geometry = await overlay.evaluate((svg) => {
    const labels = svg.parentElement!.querySelector('.detection-labels')!
    const rect = (el: Element) => {
      const r = el.getBoundingClientRect()
      return { top: r.top, height: r.height }
    }
    return {
      svg: rect(svg),
      labels: rect(labels),
      box: rect(svg.querySelector('.detection-person')!),
      label: rect(svg.parentElement!.querySelector('.detection-label')!),
    }
  })
  // The overlay must cover exactly the area the label layer does.
  expect(Math.abs(geometry.svg.top - geometry.labels.top)).toBeLessThan(1)
  expect(Math.abs(geometry.svg.height - geometry.labels.height)).toBeLessThan(1)
  // The seeded person box spans 20%-80% of frame height, so it must start a
  // fifth of the way down the player — not below it, as the square overlay
  // pushed it.
  const expectedTop = geometry.svg.top + geometry.svg.height * 0.2
  expect(Math.abs(geometry.box.top - expectedTop)).toBeLessThan(2)
  // A label sits directly on top of its own box (translateY(-100%)).
  const labelBottom = geometry.label.top + geometry.label.height
  expect(Math.abs(labelBottom - geometry.box.top)).toBeLessThan(2)

  await modal.getByRole('button', { name: '⬚ Boxes on' }).click()
  await expect(overlay).toHaveCount(0)
})

test('the Boxes toggle renders nothing for a clip the detector never ran on', async ({ page }) => {
  // Every distribution clip has no detected_objects rows, so the overlay
  // has nothing to draw: it must stay absent rather than paint an empty
  // SVG over the video or surface an error for an optional decoration.
  await page.locator('.clip-card[data-id="e2e-clip-002"]').click()
  const modal = openModal(page)
  await modal.getByRole('button', { name: '⬚ Boxes' }).click()
  await expect(modal.getByRole('button', { name: '⬚ Boxes on' })).toBeVisible()
  await expect(modal.locator('[data-testid="detection-overlay"]')).toHaveCount(0)
  await expect(page.locator('.toast')).toHaveCount(0)
})

// The seeded clips are placeholder bytes, and the Chromium Playwright ships
// cannot decode H.264 anyway, so a clip that really plays is a short VP9 file
// made by ffmpeg and served for every clip's stream. VP9 in MP4 plays in any
// Chromium, which is what lets these two tests drive the real player.
function servePlayableClips(page: Page) {
  const file = join(mkdtempSync(join(tmpdir(), 'clip-')), 'clip.mp4')
  execFileSync('ffmpeg', [
    ...['-y', '-loglevel', 'error', '-f', 'lavfi', '-i', 'testsrc=duration=12:size=320x180:rate=15'],
    ...['-c:v', 'libvpx-vp9', '-b:v', '150k', file],
  ])
  const body = readFileSync(file)
  return page.route('**/api/clips/*/stream*', async (route) => {
    const range = /bytes=(\d+)-(\d*)/.exec(route.request().headers()['range'] ?? '')
    const start = range ? Number(range[1]) : 0
    const end = range?.[2] ? Number(range[2]) : body.length - 1
    await route.fulfill({
      status: range ? 206 : 200,
      headers: {
        'content-type': 'video/mp4',
        'accept-ranges': 'bytes',
        ...(range ? { 'content-range': `bytes ${start}-${end}/${body.length}` } : {}),
      },
      body: body.subarray(start, end + 1),
    })
  })
}

test('plays a clip in the player, and the keys and controls drive it', async ({ page }) => {
  await servePlayableClips(page)
  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  const modal = openModal(page)
  const video = modal.locator('video')
  const playing = () => video.evaluate((el: HTMLVideoElement) => !el.paused && el.currentTime > 0.3)
  await expect.poll(playing, { timeout: 15_000 }).toBe(true)
  // The first picture retires the stand-in thumbnail.
  await expect(modal.locator('.video-poster')).toHaveCount(0)

  // Space pauses and resumes.
  await page.keyboard.press(' ')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.paused)).toBe(true)
  await page.keyboard.press(' ')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.paused)).toBe(false)

  // Right arrow jumps ten seconds, left goes back (and never below zero).
  const before = await video.evaluate((el: HTMLVideoElement) => el.currentTime)
  await page.keyboard.press('ArrowRight')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.currentTime)).toBeGreaterThan(before + 5)
  await page.keyboard.press('ArrowLeft')
  await page.keyboard.press('ArrowLeft')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.currentTime)).toBeLessThan(5)

  // M mutes, L loops.
  await page.keyboard.press('m')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.muted)).toBe(true)
  await page.keyboard.press('l')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.loop)).toBe(true)
  await expect(modal.locator('.modal-options input[type="checkbox"]').nth(1)).toBeChecked()

  // The player's own controls are there: its settings menu offers the speed. They
  // hide a few seconds after the last pointer movement (keys do not wake them), so
  // the pointer goes over the picture first.
  const box = (await modal.locator('video-skin').boundingBox())!
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
  await modal.getByRole('button', { name: /settings/i }).click()
  await expect(modal.getByRole('menuitem', { name: /Speed/ })).toBeVisible()
})

test('the keys the modal owns mean the same thing while the player has focus', async ({ page }) => {
  // With focus on the picture the player's own bindings are live too: M would
  // mute twice (so not at all), and L would seek ten seconds instead of looping,
  // if the modal did not keep those keys to itself.
  await servePlayableClips(page)
  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  const modal = openModal(page)
  const video = modal.locator('video')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.readyState)).toBeGreaterThanOrEqual(3)

  // Clicking the picture gives the player focus.
  await modal.locator('video-skin').click({ position: { x: 200, y: 120 } })
  await page.keyboard.press('m')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.muted)).toBe(true)

  const before = await video.evaluate((el: HTMLVideoElement) => el.currentTime)
  await page.keyboard.press('l')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.loop)).toBe(true)
  expect(await video.evaluate((el: HTMLVideoElement) => el.currentTime)).toBeLessThan(before + 5)

  // Down is the next clip here; to the player it is volume.
  const title = await modal.locator('.modal-title').textContent()
  await page.keyboard.press('ArrowDown')
  await expect(modal.locator('.modal-title')).not.toHaveText(title ?? '')
})

test("the F key and the player's Fullscreen button agree about being fullscreen", async ({ page }) => {
  // F asked the <video-skin> host to go fullscreen while the skin tracks its own
  // inner container, so after F the button still read "Enter fullscreen" and
  // clicking it did not leave.
  await servePlayableClips(page)
  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  const modal = openModal(page)
  const video = modal.locator('video')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.readyState)).toBeGreaterThanOrEqual(3)
  const isFullscreen = () => page.evaluate(() => document.fullscreenElement !== null)

  await modal.locator('video-skin').click({ position: { x: 200, y: 120 } })
  await page.keyboard.press('f')
  await expect.poll(isFullscreen).toBe(true)
  // The control reflects it, and pressing it leaves.
  const exit = modal.getByRole('button', { name: 'Exit fullscreen' })
  await modal.locator('video-skin').hover({ position: { x: 200, y: 120 } })
  await expect(exit).toBeVisible({ timeout: 10_000 })
  await exit.click()
  await expect.poll(isFullscreen).toBe(false)
  await expect(modal.getByRole('button', { name: 'Enter fullscreen' })).toBeVisible({ timeout: 10_000 })

  // F goes in and out again.
  await page.keyboard.press('f')
  await expect.poll(isFullscreen).toBe(true)
  await page.keyboard.press('f')
  await expect.poll(isFullscreen).toBe(false)
})

test('on a phone the close button does not sit on top of the player controls', async ({ page }) => {
  // The player's compact layout puts Fullscreen in the picture's top-right
  // corner, where the close button used to be drawn, so Fullscreen could not
  // be reached by touch. The modal is opened first and the window narrowed
  // after, so the Library's own phone layout stays out of what this checks.
  await servePlayableClips(page)
  // This is about the modal's layout, not about Blink: the Home Assistant job's
  // stand-in Blink reports bad credentials, and the banner that raises is fixed
  // to the top of the window above the modal, where it covers the very button
  // this test closes the modal with (its own bug, separate from this one).
  await page.route('**/api/auth/status', (route) => route.fulfill({ json: { state: 'connected' } }))
  await page.reload()
  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  const modal = openModal(page)
  await expect
    .poll(() => modal.locator('video').evaluate((el: HTMLVideoElement) => el.readyState))
    .toBeGreaterThanOrEqual(3)
  await page.setViewportSize({ width: 375, height: 700 })
  const skin = modal.locator('video-skin')
  // The skin switches to its compact layout below about 520px.
  await expect.poll(async () => (await skin.boundingBox())?.width ?? 9999).toBeLessThan(400)
  const box = (await skin.boundingBox())!
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)

  const fullscreen = modal.getByRole('button', { name: /fullscreen/i })
  await expect(fullscreen).toBeVisible({ timeout: 10_000 })
  const close = (await modal.locator('.modal-close').boundingBox({ timeout: 10_000 }))!
  const control = (await fullscreen.boundingBox({ timeout: 10_000 }))!
  const picture = (await skin.boundingBox({ timeout: 10_000 }))!
  // The close button sits above the picture, not over it...
  expect(close.y + close.height).toBeLessThanOrEqual(picture.y)
  // ...and so cannot cover Fullscreen.
  const overlaps =
    close.x < control.x + control.width &&
    control.x < close.x + close.width &&
    close.y < control.y + control.height &&
    control.y < close.y + close.height
  expect(overlaps).toBe(false)

  // It still closes the modal.
  await modal.locator('.modal-close').click({ timeout: 10_000 })
  await expect(page.locator('.modal-bg.open')).toHaveCount(0)
})

test("Space on the player's own Play/Pause button pauses and then resumes", async ({ page }) => {
  // The modal also treats Space as play/pause, so Space on the focused button used
  // to do both and cancel itself out: the second press could not resume.
  await servePlayableClips(page)
  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  const modal = openModal(page)
  const video = modal.locator('video')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => !el.paused && el.currentTime > 0.3)).toBe(true)

  await modal.getByRole('button', { name: 'Pause' }).first().focus()
  await page.keyboard.press(' ')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.paused)).toBe(true)
  await page.keyboard.press(' ')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.paused)).toBe(false)
})

test("arrow keys on the player's Volume slider change the volume instead of moving between clips", async ({ page }) => {
  // The skin's sliders use the arrow keys themselves; the modal's own Up/Down (clip)
  // and Left/Right (seek 10 s) used to run on top of them, so the volume never moved.
  await servePlayableClips(page)
  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  const modal = openModal(page)
  const video = modal.locator('video')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => !el.paused && el.currentTime > 0.3)).toBe(true)

  // The controls hide while the pointer is away; wake them, then focus the slider.
  const box = (await modal.locator('video-skin').boundingBox())!
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
  // The Volume slider lives in a popover that opens over the Mute button.
  await modal.getByRole('button', { name: /mute/i }).hover({ timeout: 10_000 })
  const volume = modal.getByRole('slider', { name: /volume/i })
  await expect(volume).toBeVisible({ timeout: 10_000 })
  await volume.focus()
  await video.evaluate((el: HTMLVideoElement) => {
    el.muted = false
    el.volume = 0.5
  })
  const title = await modal.locator('.modal-title').textContent()

  await page.keyboard.press('ArrowDown')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.volume)).toBeLessThan(0.5)
  await page.keyboard.press('ArrowUp')
  await page.keyboard.press('ArrowUp')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.volume)).toBeGreaterThan(0.5)
  // Still the same clip, and nothing seeked ten seconds.
  await expect(modal.locator('.modal-title')).toHaveText(title ?? '')
  expect(await video.evaluate((el: HTMLVideoElement) => el.currentTime)).toBeLessThan(9)
})

test("the clip modal's backdrop has no blur filter, which costs playback CPU on every frame", async ({ page }) => {
  // The playing video sits inside the backdrop, and a backdrop-filter ancestor is
  // re-applied to the whole viewport for each frame the video draws.
  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  const backdrop = openModal(page)
  await expect(backdrop).toBeVisible()
  const filters = await backdrop.evaluate((el: HTMLElement) => {
    const style = getComputedStyle(el)
    return [style.backdropFilter, style.getPropertyValue('-webkit-backdrop-filter')]
  })
  expect(filters.every((f) => f === '' || f === 'none')).toBe(true)
})
