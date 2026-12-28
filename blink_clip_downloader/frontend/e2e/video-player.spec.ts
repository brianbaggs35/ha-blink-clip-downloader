import type { Locator, Page } from '@playwright/test'
import { appApiUrl, test, expect } from './coverage-fixtures'
import { fulfillWithRange, makeClip, serveClips } from './media-fixtures'

// The clip player (Video.js 10's <video-player>/<video-skin> around a native
// <video>) driven the way a person drives it: its own controls, its own hotkeys,
// moving between clips, and what it does when a clip cannot play. library-modal.spec.ts
// covers the modal around it (keys the modal owns, layout, download link); these
// are the playback paths. The clip is a real VP9 MP4 made by ffmpeg because the
// Chromium Playwright ships cannot decode H.264, which is what the cameras record,
// so what these prove is that the page and the player work together, not that a
// camera's own encoding plays.

test.beforeEach(async ({ page }) => {
  // The Home Assistant job's stand-in Blink reports bad credentials, and the banner
  // that raises is fixed above the modal; this is about the player, not Blink.
  await page.route('**/api/auth/status', (route) => route.fulfill({ json: { state: 'connected' } }))
  await page.addInitScript(() => {
    const seen: string[] = []
    ;(window as unknown as { __csp: string[] }).__csp = seen
    document.addEventListener('securitypolicyviolation', (e) => seen.push(`${e.violatedDirective} ${e.blockedURI}`))
  })
  await page.goto('/?tab=library')
  // Attached, not visible: on a phone the tabs are behind the menu button.
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]', { state: 'attached' })
})

// Made once per worker, the first time a test needs it (ffmpeg takes a moment).
let long: Buffer | undefined
let short: Buffer | undefined
const longClip = () => (long ??= makeClip(12))
const shortClip = () => (short ??= makeClip(3))

const modalOf = (page: Page) => page.locator('.modal-bg.open')
const videoOf = (page: Page) => modalOf(page).locator('video')
const isPlaying = (video: Locator) => video.evaluate((el: HTMLVideoElement) => !el.paused && el.currentTime > 0.3)

/** The skin hides its controls until the pointer moves over the picture. */
async function wakeControls(page: Page) {
  const box = (await modalOf(page).locator('video-skin').boundingBox())!
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
}

async function openClip(page: Page, id = 'e2e-clip-000') {
  await page.locator(`.clip-card[data-id="${id}"]`).click()
  await expect.poll(() => isPlaying(videoOf(page)), { timeout: 15_000 }).toBe(true)
}

test("the player's own Play/Pause button pauses and resumes the clip", async ({ page }) => {
  await serveClips(page, longClip())
  await openClip(page)

  await wakeControls(page)
  // The skin has a big button over the picture and the control bar's own; the bar's is the one to press.
  const barButton = modalOf(page).locator('media-play-button.media-button:not(.video-controls-center-button)')
  await barButton.click()
  await expect.poll(() => videoOf(page).evaluate((el: HTMLVideoElement) => el.paused)).toBe(true)
  await barButton.click()
  await expect.poll(() => videoOf(page).evaluate((el: HTMLVideoElement) => el.paused)).toBe(false)
  expect(await page.evaluate(() => (window as unknown as { __csp: string[] }).__csp)).toEqual([])
})

test("clicking the player's Seek slider jumps to that point in the clip", async ({ page }) => {
  await serveClips(page, longClip())
  await openClip(page)

  await wakeControls(page)
  const slider = modalOf(page).locator('media-time-slider')
  const box = (await slider.boundingBox())!
  await page.mouse.click(box.x + box.width * 0.75, box.y + box.height / 2)
  // 12 s clip, so a click three quarters of the way along lands near 9 s.
  await expect
    .poll(() => videoOf(page).evaluate((el: HTMLVideoElement) => el.currentTime), { timeout: 10_000 })
    .toBeGreaterThan(7)
})

test("the player's Mute button mutes and unmutes the clip", async ({ page }) => {
  await serveClips(page, longClip())
  await openClip(page)

  await wakeControls(page)
  const muted = () => videoOf(page).evaluate((el: HTMLVideoElement) => el.muted)
  const wasMuted = await muted()
  await modalOf(page)
    .getByRole('button', { name: /^(Mute|Unmute)$/ })
    .click()
  await expect.poll(muted).toBe(!wasMuted)
  await modalOf(page)
    .getByRole('button', { name: /^(Mute|Unmute)$/ })
    .click()
  await expect.poll(muted).toBe(wasMuted)
})

test("the player's own hotkeys work while it has focus: K, J, a digit, and the speed keys", async ({ page }) => {
  // These are documented in DOCS.md and are the skin's, not the modal's.
  await serveClips(page, longClip())
  await openClip(page)
  await modalOf(page)
    .locator('video-skin')
    .click({ position: { x: 200, y: 120 } })
  const video = videoOf(page)

  await page.keyboard.press('k')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.paused)).toBe(true)
  await page.keyboard.press('k')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.paused)).toBe(false)

  await page.keyboard.press('5')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.currentTime / el.duration)).toBeGreaterThan(0.45)
  // J goes back ten seconds, which from the middle of a 12 s clip is near the start.
  await page.keyboard.press('j')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => el.currentTime)).toBeLessThan(3)

  const rate = () => video.evaluate((el: HTMLVideoElement) => el.playbackRate)
  // The player reads its own copy of the rate, which catches up a moment after
  // the video's: a key pressed before then steps from the old speed (BCD-267).
  const playerRate = () =>
    modalOf(page)
      .locator('video-player')
      .evaluate((el) => (el as unknown as { store: { state: { playbackRate: number } } }).store.state.playbackRate)
  await page.keyboard.press('>')
  await expect.poll(playerRate).toBeGreaterThan(1)
  await expect.poll(rate).toBeGreaterThan(1)
  await page.keyboard.press('<')
  await expect.poll(rate).toBe(1)
})

test("the player's Speed menu changes the playback rate", async ({ page }) => {
  await serveClips(page, longClip())
  await openClip(page)

  await wakeControls(page)
  await modalOf(page)
    .getByRole('button', { name: /settings/i })
    .click()
  await modalOf(page).getByRole('menuitem', { name: /Speed/ }).click()
  const options = modalOf(page).getByRole('menuitemradio')
  await expect(options.first()).toBeVisible()
  const fast = options.filter({ hasText: /^\s*(1\.5|2)/ }).first()
  await fast.click()
  await expect.poll(() => videoOf(page).evaluate((el: HTMLVideoElement) => el.playbackRate)).toBeGreaterThan(1)
})

test('moving to the next clip while one plays starts the next clip, and only that one', async ({ page }) => {
  const requests: Record<string, string[]> = {}
  await serveClips(page, longClip(), requests)
  await openClip(page)
  const first = await modalOf(page).locator('.modal-title').textContent()

  await page.keyboard.press('ArrowDown')
  await expect(modalOf(page).locator('.modal-title')).not.toHaveText(first ?? '')
  await expect.poll(() => isPlaying(videoOf(page)), { timeout: 15_000 }).toBe(true)
  await expect(modalOf(page).locator('video')).toHaveCount(1)
  expect(Object.keys(requests).length).toBeGreaterThanOrEqual(2)
})

test('pressing next several times in a row settles on one clip that plays', async ({ page }) => {
  await serveClips(page, longClip())
  await openClip(page)
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))

  for (let i = 0; i < 4; i++) await page.keyboard.press('ArrowDown')
  await expect.poll(() => isPlaying(videoOf(page)), { timeout: 15_000 }).toBe(true)
  await expect(modalOf(page).locator('.video-fallback')).toHaveCount(0)
  expect(errors).toEqual([])
})

test('a clip that cannot be decoded shows the download fallback, and the next clip plays again', async ({ page }) => {
  await page.route('**/api/clips/e2e-clip-000/stream*', (route) =>
    route.fulfill({ status: 200, contentType: 'video/mp4', body: Buffer.from('this is not a video') }),
  )
  await page.route('**/api/clips/*/stream*', (route) => {
    if (route.request().url().includes('e2e-clip-000')) return route.fallback()
    return fulfillWithRange(route, longClip())
  })
  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  await expect(modalOf(page).locator('.video-fallback')).toContainText("isn't available", { timeout: 15_000 })
  await expect(
    modalOf(page)
      .getByRole('link', { name: /Download/ })
      .first(),
  ).toBeVisible()

  await page.keyboard.press('ArrowDown')
  await expect(modalOf(page).locator('.video-fallback')).toHaveCount(0)
  await expect.poll(() => isPlaying(videoOf(page)), { timeout: 15_000 }).toBe(true)
})

test('closing the modal stops the clip and releases its source, and opening it again plays', async ({ page }) => {
  await serveClips(page, longClip())
  await openClip(page)

  await page.keyboard.press('Escape')
  await expect(page.locator('.modal-bg.open')).toHaveCount(0)
  const state = await page
    .locator('.modal-bg video')
    .first()
    .evaluate((el: HTMLVideoElement) => ({ paused: el.paused, src: el.getAttribute('src') ?? '' }))
  expect(state).toEqual({ paused: true, src: '' })

  await openClip(page)
})

test('with Auto-play next on, a clip that ends moves on to the next one', async ({ page }) => {
  await serveClips(page, shortClip())
  await openClip(page)
  const first = await modalOf(page).locator('.modal-title').textContent()
  await modalOf(page).getByLabel('Auto-play next clip').check()

  await expect(modalOf(page).locator('.modal-title')).not.toHaveText(first ?? '', { timeout: 20_000 })
  await expect.poll(() => isPlaying(videoOf(page)), { timeout: 15_000 }).toBe(true)
})

test('with Loop on, a clip that reaches its end starts again instead of stopping', async ({ page }) => {
  await serveClips(page, shortClip())
  await openClip(page)
  await page.keyboard.press('l')
  await expect.poll(() => videoOf(page).evaluate((el: HTMLVideoElement) => el.loop)).toBe(true)

  // 3 s clip: after more than one pass it is still playing, early in the clip.
  await page.waitForTimeout(4500)
  const state = await videoOf(page).evaluate((el: HTMLVideoElement) => ({ ended: el.ended, paused: el.paused }))
  expect(state).toEqual({ ended: false, paused: false })
})

test.describe('on a phone', () => {
  test.use({ hasTouch: true, viewport: { width: 390, height: 800 } })

  test('a tap opens the clip, a tap on the picture pauses it, and the Play button resumes it', async ({ page }) => {
    await serveClips(page, longClip())
    await page.locator('.clip-card[data-id="e2e-clip-000"]').tap()
    await expect.poll(() => isPlaying(videoOf(page)), { timeout: 15_000 }).toBe(true)

    const paused = () => videoOf(page).evaluate((el: HTMLVideoElement) => el.paused)
    // Tapping the picture pauses it, and the control bar's own button resumes it.
    await modalOf(page).locator('video-skin').tap()
    await expect.poll(paused).toBe(true)
    await modalOf(page).locator('media-play-button.media-button:not(.video-controls-center-button)').tap()
    await expect.poll(paused).toBe(false)
  })
})

test('the server answers a range request for a clip the way a player needs @standalone', async ({ page }) => {
  // The player seeks with Range requests; the other specs here answer them from a
  // mock, so this is the one that asks the real route (e2e-biometrics-source is the
  // seeded clip with a real video file behind it). The Home Assistant job checks the
  // same through ingress in ha_integration_smoke.mjs.
  const url = appApiUrl('/api/clips/e2e-biometrics-source/stream')
  const whole = await page.request.get(url)
  expect(whole.status()).toBe(200)
  expect(whole.headers()['accept-ranges']).toBe('bytes')
  expect(whole.headers()['content-type']).toContain('video/mp4')
  const size = (await whole.body()).length

  const part = await page.request.get(url, { headers: { range: 'bytes=0-99' } })
  expect(part.status()).toBe(206)
  expect(part.headers()['content-range']).toBe(`bytes 0-99/${size}`)
  expect((await part.body()).length).toBe(100)

  const tail = await page.request.get(url, { headers: { range: `bytes=${size - 10}-` } })
  expect(tail.status()).toBe(206)
  expect((await tail.body()).length).toBe(10)

  const beyond = await page.request.get(url, { headers: { range: `bytes=${size + 100}-` } })
  expect(beyond.status()).toBe(416)
})
