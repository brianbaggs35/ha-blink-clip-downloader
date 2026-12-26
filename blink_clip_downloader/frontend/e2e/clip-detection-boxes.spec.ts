import { execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import type { Page } from '@playwright/test'
import { test, expect } from './coverage-fixtures'
import { serveClips } from './media-fixtures'

// The Boxes overlay against the *picture*. The player letterboxes the picture
// inside its own 16:9, 62vh-capped area, and a detection box is a fraction of the
// picture's frame, so what matters is that the overlay lands on the picture and
// not merely on the player. library-modal.spec.ts checks the boxes against the
// overlay's own label layer, which cannot tell the two apart. Real VP9 clips of
// several shapes (Chromium here cannot decode the cameras' H.264) with the
// detector's answer served directly.

const CLIP = 'e2e-clip-004'

// Made once per shape and worker: ffmpeg takes a moment.
const made = new Map<string, Buffer>()
function clipOf(width: number, height: number): Buffer {
  const key = `${width}x${height}`
  if (!made.has(key)) {
    const file = join(mkdtempSync(join(tmpdir(), 'boxes-clip-')), 'clip.mp4')
    execFileSync('ffmpeg', [
      ...['-y', '-loglevel', 'error', '-f', 'lavfi', '-i', `testsrc=duration=8:size=${key}:rate=15`],
      ...['-c:v', 'libvpx-vp9', '-b:v', '150k', file],
    ])
    made.set(key, readFileSync(file))
  }
  return made.get(key)!
}

async function openWithBoxes(page: Page, width: number, height: number) {
  await page.route('**/api/auth/status', (route) => route.fulfill({ json: { state: 'connected' } }))
  // One box over the whole frame and one over its top-left quarter, both at the start.
  await page.route('**/api/ai/detections/*', (route) =>
    route.fulfill({
      json: {
        objects: [
          { label: 'person', confidence: 0.9, track_id: 1, offset_seconds: 0, box: [0, 0, 1, 1] },
          { label: 'car', confidence: 0.9, track_id: 2, offset_seconds: 0, box: [0, 0, 0.5, 0.5] },
        ],
      },
    }),
  )
  await serveClips(page, clipOf(width, height))
  await page.goto('/?tab=library')
  // Attached, not visible: on a phone the tabs are behind the menu button.
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]', { state: 'attached' })
  await page.locator(`.clip-card[data-id="${CLIP}"]`).click()
  const modal = page.locator('.modal-bg.open')
  await expect
    .poll(() => modal.locator('video').evaluate((v: HTMLVideoElement) => v.readyState))
    .toBeGreaterThanOrEqual(2)
  // Paused on the first frame, so the boxes (timed to the start) are on screen.
  await modal.locator('video').evaluate((v: HTMLVideoElement) => {
    v.pause()
    v.currentTime = 0
  })
  await modal.getByRole('button', { name: '⬚ Boxes' }).click()
  await expect(modal.locator('[data-testid="detection-overlay"]')).toBeVisible()
  return modal
}

/** Where the overlay is, and where the picture is inside the <video> element
 *  (object-fit: contain), in page coordinates. */
async function geometry(page: Page) {
  return page.evaluate(() => {
    const video = document.querySelector<HTMLVideoElement>('.modal-bg.open video')!
    const overlay = document.querySelector('.modal-bg.open [data-testid="detection-overlay"]')!.getBoundingClientRect()
    const area = video.getBoundingClientRect()
    const scale = Math.min(area.width / video.videoWidth, area.height / video.videoHeight)
    const width = video.videoWidth * scale
    const height = video.videoHeight * scale
    return {
      overlay: { x: overlay.x, y: overlay.y, width: overlay.width, height: overlay.height },
      picture: { x: area.x + (area.width - width) / 2, y: area.y + (area.height - height) / 2, width, height },
      area: { width: area.width, height: area.height },
    }
  })
}

function expectOverlayOnPicture(g: Awaited<ReturnType<typeof geometry>>) {
  for (const key of ['x', 'y', 'width', 'height'] as const) {
    expect(Math.abs(g.overlay[key] - g.picture[key]), key).toBeLessThan(1.5)
  }
}

for (const [width, height, viewport, name] of [
  [
    320,
    180,
    { width: 1280, height: 720 },
    'a 16:9 clip in a laptop-sized window, where the player is capped by height',
  ],
  [320, 180, { width: 1280, height: 1000 }, 'a 16:9 clip in a tall window, where the picture fills the player'],
  [320, 240, { width: 1280, height: 720 }, 'a 4:3 clip'],
  [180, 320, { width: 1280, height: 720 }, 'a portrait clip'],
  [320, 180, { width: 390, height: 800 }, 'a 16:9 clip on a phone'],
] as const) {
  test(`the boxes cover exactly the picture of ${name}`, async ({ page }) => {
    await page.setViewportSize(viewport)
    await openWithBoxes(page, width, height)
    const g = await geometry(page)
    expectOverlayOnPicture(g)
    // The picture is the shape of the clip, whatever the player's area is.
    expect(Math.abs(g.overlay.width / g.overlay.height - width / height)).toBeLessThan(0.02)
  })
}

test('a box lands on the same part of the picture as it covers of the frame', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 })
  const modal = await openWithBoxes(page, 320, 240)
  const g = await geometry(page)
  const car = await modal.locator('.detection-vehicle').first().boundingBox()
  // The car box is the top-left quarter of the frame. The measured rect includes
  // its 2px stroke (1px outside each edge), hence the 3px of room.
  expect(Math.abs(car!.x - g.picture.x)).toBeLessThan(3)
  expect(Math.abs(car!.y - g.picture.y)).toBeLessThan(3)
  expect(Math.abs(car!.width - g.picture.width / 2)).toBeLessThan(3)
  expect(Math.abs(car!.height - g.picture.height / 2)).toBeLessThan(3)
})

test('the boxes stay on the picture through theater mode and a window resize', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 })
  const modal = await openWithBoxes(page, 320, 180)
  expectOverlayOnPicture(await geometry(page))

  await modal.getByRole('button', { name: '⊞ Theater' }).click()
  await expect(modal.locator('.modal.theater')).toBeVisible()
  expectOverlayOnPicture(await geometry(page))

  await page.setViewportSize({ width: 900, height: 1000 })
  await expect.poll(async () => (await geometry(page)).area.width).toBeLessThan(900)
  expectOverlayOnPicture(await geometry(page))
})

test('the boxes go fullscreen with the picture and still cover it', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 })
  const modal = await openWithBoxes(page, 320, 180)
  const inFullscreen = () =>
    page.evaluate(() => {
      const element = document.fullscreenElement
      return element?.contains(document.querySelector('.modal-bg.open [data-testid="detection-overlay"]')) ?? false
    })
  expect(await inFullscreen()).toBe(false)

  await page.keyboard.press('f')
  await expect.poll(inFullscreen).toBe(true)
  await expect(modal.locator('[data-testid="detection-overlay"]')).toBeVisible()
  expectOverlayOnPicture(await geometry(page))

  await page.keyboard.press('f')
  await expect.poll(() => page.evaluate(() => document.fullscreenElement === null)).toBe(true)
  await expect(modal.locator('[data-testid="detection-overlay"]')).toBeVisible()
  expectOverlayOnPicture(await geometry(page))
})
