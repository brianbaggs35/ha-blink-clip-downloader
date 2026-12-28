import type { Page, Route } from '@playwright/test'
import { test, expect } from './coverage-fixtures'
import { makeClip, serveClips } from './media-fixtures'

// The AI side of the clip modal against a real, playing clip (VP9 made by ffmpeg;
// the Chromium Playwright ships cannot decode the cameras' H.264): the detection
// boxes following playback, opening a clip at an event's moment, the verdict the
// panel shows, the verdict-feedback flow, the keys the modal leaves to the panel's
// own fields, and the layout on a phone. The detector's and the model's answers are
// served directly (producing them for real needs a running YOLO and a paid model),
// the same "mock the API layer, not the application" approach clip-security-panel
// and live-view use. Where the boxes sit against the picture is
// clip-detection-boxes.spec.ts; the dropdown's keys are clip-modal-dropdown-keys.spec.ts.

const CLIP = 'e2e-clip-004'

let media: Buffer | undefined

function result(over: Record<string, unknown> = {}) {
  return {
    clip_id: CLIP,
    camera: 'Front Door',
    model: 'llava',
    is_suspicious: true,
    confidence: 0.82,
    summary: 'A person is standing at the driver door of the vehicle.',
    frame_count: 5,
    analyzed_at: '2026-01-05T10:00:00Z',
    response_text: '{"suspicious": true}',
    detected_objects: [],
    audio_labels: [],
    security_events: [],
    ...over,
  }
}

function box(label: string, offset: number, x = 0.1) {
  return { label, confidence: 0.9, track_id: offset + 1, offset_seconds: offset, box: [x, 0.1, x + 0.2, 0.9] }
}

async function setup(page: Page, analysis: Record<string, unknown> | null = result()) {
  await page.route('**/api/auth/status', (route) => route.fulfill({ json: { state: 'connected' } }))
  await page.route(`**/api/ai/results/${CLIP}`, (route) => route.fulfill({ json: analysis }))
  await serveClips(page, (media ??= makeClip(12)))
}

async function open(page: Page, id = CLIP) {
  await page.goto('/?tab=library')
  // Attached, not visible: on a phone the tabs are behind the menu button.
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]', { state: 'attached' })
  await page.locator(`.clip-card[data-id="${id}"]`).click()
  const modal = page.locator('.modal-bg.open')
  await expect
    .poll(() => modal.locator('video').evaluate((v: HTMLVideoElement) => v.readyState), { timeout: 15_000 })
    .toBeGreaterThanOrEqual(2)
  return modal
}

const seek = (modal: ReturnType<Page['locator']>, seconds: number) =>
  modal.locator('video').evaluate((v: HTMLVideoElement, t) => {
    v.pause()
    v.currentTime = t
  }, seconds)

/** A stateful stand-in for the verdict-feedback endpoints. */
async function serveFeedback(page: Page) {
  let stored: Record<string, unknown> | null = null
  const posted: Record<string, unknown>[] = []
  await page.route(`**/api/ai/feedback/${CLIP}`, async (route: Route) => {
    const method = route.request().method()
    if (method === 'POST') {
      const body = route.request().postDataJSON()
      posted.push(body)
      stored = {
        id: 1,
        clip_id: CLIP,
        camera: 'Front Door',
        correct: body.correct,
        correction_note: body.correction_note ?? '',
      }
      return route.fulfill({ json: { ok: true } })
    }
    if (method === 'DELETE') {
      stored = null
      return route.fulfill({ json: { ok: true } })
    }
    return route.fulfill({ json: stored })
  })
  return { posted }
}

test('the boxes appear at the moment they were seen and not before or after it', async ({ page }) => {
  await setup(page)
  await page.route('**/api/ai/detections/*', (route) =>
    route.fulfill({ json: { objects: [box('person', 1), box('car', 6, 0.5), box('dog', 10, 0.3)] } }),
  )
  const modal = await open(page)
  await seek(modal, 1)
  await modal.getByRole('button', { name: '⬚ Boxes' }).click()
  const labels = modal.locator('.detection-label')
  await expect(labels).toHaveText(['person'])
  await expect(modal.locator('rect.detection-person')).toHaveCount(1)

  await seek(modal, 6)
  await expect(labels).toHaveText(['car'])
  await expect(modal.locator('rect.detection-vehicle')).toHaveCount(1)

  await seek(modal, 10)
  await expect(labels).toHaveText(['dog'])
  await expect(modal.locator('rect.detection-other')).toHaveCount(1)

  // Between sampled frames, beyond half the spacing from any of them, nothing is drawn.
  await seek(modal, 3.5)
  await expect(modal.locator('[data-testid="detection-overlay"]')).toHaveCount(0)
})

test('the boxes follow playback by themselves, without being seeked', async ({ page }) => {
  await setup(page)
  await page.route('**/api/ai/detections/*', (route) =>
    route.fulfill({ json: { objects: [box('person', 0), box('car', 4, 0.5)] } }),
  )
  const modal = await open(page)
  await modal.locator('video').evaluate((v: HTMLVideoElement) => {
    v.pause()
    v.currentTime = 0
  })
  await modal.getByRole('button', { name: '⬚ Boxes' }).click()
  await expect(modal.locator('.detection-label')).toHaveText(['person'])
  await modal.locator('video').evaluate((v: HTMLVideoElement) => {
    v.currentTime = 2.5
    return v.play()
  })
  await expect(modal.locator('.detection-label')).toHaveText(['car'], { timeout: 10_000 })
})

test("Boxes stays on when moving to the next clip, and draws that clip's boxes, not the last one's", async ({
  page,
}) => {
  await setup(page)
  await page.route('**/api/ai/detections/*', async (route) => {
    const id = route.request().url().split('/').pop()
    // Only the clip the test opens has a person; every other clip has a car.
    await route.fulfill({ json: { objects: [box(id === CLIP ? 'person' : 'car', 0)] } })
  })
  const modal = await open(page)
  await seek(modal, 0)
  await modal.getByRole('button', { name: '⬚ Boxes' }).click()
  await expect(modal.locator('.detection-label')).toHaveText(['person'])
  const title = await modal.locator('.modal-title').innerText()

  await page.keyboard.press('ArrowDown')
  await expect(modal.locator('.modal-title')).not.toHaveText(title)
  await expect(modal.getByRole('button', { name: '⬚ Boxes on' })).toBeVisible()
  await expect(modal.locator('video'))
    .toHaveJSProperty('readyState', 4, { timeout: 15_000 })
    .catch(() => {})
  await seek(modal, 0)
  await expect(modal.locator('.detection-label')).toHaveText(['car'])
})

test("a clip opened at an event's moment starts playing there, not from the top", async ({ page }) => {
  await page.route('**/api/auth/status', (route) => route.fulfill({ json: { state: 'connected' } }))
  await serveClips(page, (media ??= makeClip(12)))
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="security"]').click()
  // Seeded: the impact candidate on e2e-clip-004 is at 0:06.
  const row = page.locator('.security-row', { hasText: 'Impact candidate' })
  await row.getByRole('button', { name: 'Show evidence' }).click()
  const detail = row.locator('[data-testid="security-detail"]')
  await expect(detail.locator('.security-detail-time').last()).toHaveText('0:06')
  await detail.locator('.security-detail-time').last().click()

  const video = page.locator('.modal-bg.open video')
  await expect
    .poll(() => video.evaluate((v: HTMLVideoElement) => v.readyState), { timeout: 15_000 })
    .toBeGreaterThanOrEqual(2)
  // Playing from 6 s: well past the top, and not yet at the end of the 12 s clip.
  await expect
    .poll(() => video.evaluate((v: HTMLVideoElement) => v.currentTime), { timeout: 15_000 })
    .toBeGreaterThanOrEqual(5.9)
  expect(await video.evaluate((v: HTMLVideoElement) => v.currentTime)).toBeLessThan(11)

  // Moving to another clip starts that one from the top again.
  await page.keyboard.press('ArrowDown')
  await expect.poll(() => video.evaluate((v: HTMLVideoElement) => v.currentTime), { timeout: 15_000 }).toBeLessThan(3)
})

test('a suspicious verdict says so in the badge, the summary and the confidence', async ({ page }) => {
  await setup(
    page,
    result({
      detected_objects: [
        { label: 'person', count: 1, detections: 6, max_confidence: 0.91 },
        { label: 'car', count: 2, detections: 5, max_confidence: 0.88 },
      ],
    }),
  )
  const modal = await open(page)
  await modal.locator('.ai-panel-hdr').click()
  const verdict = modal.locator('.ai-verdict')
  await expect(verdict).toHaveClass(/is-suspicious/)
  await expect(verdict.locator('.ai-badge-suspicious')).toContainText('Suspicious')
  await expect(verdict).toContainText('82% confidence')
  await expect(verdict).toContainText('A person is standing at the driver door of the vehicle.')
  await expect(modal.locator('.ai-verdict-meter-fill')).toHaveAttribute('style', /width: 82%/)
  await expect(modal.getByText('Model: llava')).toBeVisible()
  await expect(modal.getByText('5 frame(s) analyzed')).toBeVisible()
  // BCD-95's count: one person, two cars, however many boxes sit behind each chip.
  const chips = modal.locator('.detection-chip')
  await expect(chips).toHaveText(['🧍 1 person', '🚗 2 cars'])
  await expect(chips.first()).toHaveAttribute('title', /6 detection\(s\)/)
})

test('a clear verdict says so', async ({ page }) => {
  await setup(page, result({ is_suspicious: false, confidence: 0.64, summary: 'A delivery driver left a parcel.' }))
  const modal = await open(page)
  await modal.locator('.ai-panel-hdr').click()
  await expect(modal.locator('.ai-verdict')).toHaveClass(/is-clear/)
  await expect(modal.locator('.ai-badge-clean')).toContainText('Clear')
  await expect(modal.locator('.ai-verdict')).toContainText('64% confidence')
})

test('the chip count and the overlay disagree on purpose when one person was boxed twice', async ({ page }) => {
  // BCD-95 counts a person boxed twice (whole body and upper body) once, in the chips; the overlay
  // draws the detector's own boxes, so both are on screen.
  await setup(page, result({ detected_objects: [{ label: 'person', count: 1, detections: 2, max_confidence: 0.9 }] }))
  await page.route('**/api/ai/detections/*', (route) =>
    route.fulfill({
      json: {
        objects: [
          { label: 'person', confidence: 0.9, track_id: 1, offset_seconds: 0, box: [0.1, 0.1, 0.4, 0.9] },
          { label: 'person', confidence: 0.6, track_id: 2, offset_seconds: 0, box: [0.12, 0.1, 0.38, 0.4] },
        ],
      },
    }),
  )
  const modal = await open(page)
  await seek(modal, 0)
  await modal.locator('.ai-panel-hdr').click()
  await modal.getByRole('button', { name: '⬚ Boxes' }).click()
  await expect(modal.locator('.detection-chip')).toHaveText(['🧍 1 person'])
  await expect(modal.locator('.detection-box')).toHaveCount(2)
})

test('"Incorrect" on a suspicious verdict proposes the opposite correction, and Change and Clear undo it', async ({
  page,
}) => {
  await setup(page)
  const { posted } = await serveFeedback(page)
  const modal = await open(page)
  await modal.locator('.ai-panel-hdr').click()

  await modal.getByRole('button', { name: '👎 Incorrect' }).click()
  const form = modal.locator('.ai-feedback-form')
  await expect(form.getByLabel('Should not have been flagged suspicious')).toBeVisible()
  await form.getByLabel('Feedback note').fill('It was the neighbour')
  await form.getByLabel('Should not have been flagged suspicious').check()
  await form.getByRole('button', { name: 'Submit' }).click()
  await expect(page.getByText('Feedback recorded — thanks!')).toBeVisible()
  expect(posted).toEqual([{ correct: false, correction_note: 'It was the neighbour', corrected_suspicious: false }])
  await expect(modal.getByText('Marked incorrect')).toContainText('It was the neighbour')

  await modal.getByRole('button', { name: 'Clear' }).click()
  await expect(page.getByText('Feedback cleared')).toBeVisible()
  await expect(modal.getByText('Was this verdict correct?')).toBeVisible()

  await modal.getByRole('button', { name: '👍 Correct' }).click()
  await expect(modal.getByText('👍 Marked correct')).toBeVisible()
  expect(posted.at(-1)).toEqual({ correct: true })
})

test('"Incorrect" on a clear verdict proposes flagging it suspicious', async ({ page }) => {
  await setup(page, result({ is_suspicious: false }))
  const { posted } = await serveFeedback(page)
  const modal = await open(page)
  await modal.locator('.ai-panel-hdr').click()
  await modal.getByRole('button', { name: '👎 Incorrect' }).click()
  await modal.getByLabel('Should have been flagged suspicious instead').check()
  await modal.getByRole('button', { name: 'Submit' }).click()
  await expect(page.getByText('Feedback recorded — thanks!')).toBeVisible()
  expect(posted).toEqual([{ correct: false, correction_note: '', corrected_suspicious: true }])
})

test('a feedback request that fails says so and leaves the question in place', async ({ page }) => {
  await setup(page)
  await page.route(`**/api/ai/feedback/${CLIP}`, (route) =>
    route.request().method() === 'POST'
      ? route.fulfill({ status: 500, json: { error: 'nope' } })
      : route.fulfill({ json: null }),
  )
  const modal = await open(page)
  await modal.locator('.ai-panel-hdr').click()
  await modal.getByRole('button', { name: '👍 Correct' }).click()
  await expect(page.getByText('Failed to save feedback')).toBeVisible()
  await expect(modal.getByText('Was this verdict correct?')).toBeVisible()
})

test('typing in the feedback note does not drive the player, and Space on a panel button presses it', async ({
  page,
}) => {
  await setup(page)
  await serveFeedback(page)
  const modal = await open(page)
  const video = modal.locator('video')
  await expect.poll(() => video.evaluate((v: HTMLVideoElement) => !v.paused && v.currentTime > 0.3)).toBe(true)
  await modal.locator('.ai-panel-hdr').click()
  await modal.getByRole('button', { name: '👎 Incorrect' }).click()

  const note = modal.getByLabel('Feedback note')
  await note.focus()
  // Space, F, M, L and the arrows are all just text and cursor movement in a field.
  await page.keyboard.type('f m l ')
  await page.keyboard.press('ArrowLeft')
  await expect(note).toHaveValue('f m l ')
  expect(
    await video.evaluate((v: HTMLVideoElement) => ({
      paused: v.paused,
      muted: v.muted,
      full: document.fullscreenElement !== null,
    })),
  ).toEqual({
    paused: false,
    muted: false,
    full: false,
  })

  // Space on a focused button presses that button; it does not also pause the clip.
  await modal.getByRole('button', { name: 'Cancel' }).focus()
  await page.keyboard.press(' ')
  await expect(modal.locator('#clip-ai-feedback-note')).toHaveCount(0)
  expect(await video.evaluate((v: HTMLVideoElement) => v.paused)).toBe(false)
})

// test.use rather than browser.newContext(): a context made by hand does not carry the
// project's storageState, which the Home Assistant and sign-in runs need to get past the login.
test.describe('on a phone', () => {
  test.use({ viewport: { width: 360, height: 700 }, hasTouch: true, isMobile: true })

  test('the open AI panel, Boxes and a real clip fit the screen with nothing wider than it', async ({ page }) => {
    await setup(
      page,
      result({
        summary: 'A very long summary of what the model saw, '.repeat(12),
        detected_objects: [{ label: 'person', count: 3, detections: 9, max_confidence: 0.9 }],
        severity: 'critical',
        risk_score: 80,
        evidence_quality: 0.9,
        security_events: [
          {
            id: 1,
            clip_id: CLIP,
            camera: 'Front Door',
            event_type: 'impact_candidate',
            severity: 'critical',
            confidence: 0.8,
            risk_score: 80,
            evidence_quality: 0.9,
            detail: 'Possible impact with the Silver Kia parked at the far end of the driveway next to the garage door',
            subject_label: 'person',
            track_id: 1,
            asset_name: '',
            asset_type: '',
            start_offset: 6,
            end_offset: 7,
            evidence: {},
          },
        ],
      }),
    )
    await page.route('**/api/ai/detections/*', (route) => route.fulfill({ json: { objects: [box('person', 0)] } }))
    await page.goto('/?tab=library')
    await page.locator(`.clip-card[data-id="${CLIP}"]`).tap()
    const modal = page.locator('.modal-bg.open')
    await expect
      .poll(() => modal.locator('video').evaluate((v: HTMLVideoElement) => v.readyState))
      .toBeGreaterThanOrEqual(2)
    await modal.getByRole('button', { name: '⬚ Boxes' }).tap()
    await modal.locator('.ai-panel-hdr').tap()
    await expect(modal.locator('.ai-verdict')).toBeVisible()
    await expect(modal.locator('[data-testid="ai-security"]')).toBeVisible()

    const overflow = await page.evaluate(() => {
      const bg = document.querySelector<HTMLElement>('.modal-bg.open')!
      const wide = [...bg.querySelectorAll<HTMLElement>('.modal-body *')]
        .filter((el) => el.getBoundingClientRect().right > bg.clientWidth + 1)
        .map((el) => `${el.tagName}.${el.className}`)
      return { scroll: bg.scrollWidth, client: bg.clientWidth, document: document.documentElement.scrollWidth, wide }
    })
    expect(overflow.scroll).toBeLessThanOrEqual(overflow.client)
    expect(overflow.document).toBeLessThanOrEqual(360)
    expect(overflow.wide).toEqual([])
  })
})
