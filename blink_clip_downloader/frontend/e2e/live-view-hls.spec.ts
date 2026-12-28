import type { Page } from '@playwright/test'
import { appPathname, test, expect } from './coverage-fixtures'
import { livePlaylist, makeHls, type HlsFiles } from './media-fixtures'

// Live View with a real stream. live-view.spec.ts mocks the API but hands the
// player an empty playlist; here the playlist is real (a VP9 fMP4 HLS stream
// made by ffmpeg, growing the way live_view.py's session does while ffmpeg runs),
// so hls.js, the media element and the player's own bookkeeping all run for real.
// What cannot be covered here: H.264 MPEG-TS from a real Blink camera (the
// Chromium Playwright ships cannot decode H.264) and Safari's native HLS
// engine (only the choice between the two engines is checked).

const SEGMENT_MS = 2000

interface LiveMock {
  /** Every media/playlist request: [session id, file name]. */
  requests: Array<[string, string]>
  /** POST bodies of /start, /stop and /heartbeat in order, as [path, body]. */
  calls: Array<[string, string]>
  /** Sessions started so far, in order. */
  started: string[]
  /** Makes the next request for this file answer with this status (once). */
  failOnce: Map<string, number>
  /** Make every playlist request answer with this status, from now on. */
  playlistStatus: { value: number }
}

/** A stand-in for the add-on's /api/liveview routes with a real, growing stream. */
async function mockLiveView(page: Page, hls: HlsFiles): Promise<LiveMock> {
  const mock: LiveMock = {
    requests: [],
    calls: [],
    started: [],
    failOnce: new Map(),
    playlistStatus: { value: 200 },
  }
  const startedAt = new Map<string, number>()
  let active: { session_id: string; camera: string } | null = null
  const json = (route: import('@playwright/test').Route, body: unknown) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })

  // The Home Assistant job's stand-in Blink reports bad credentials, and the
  // banner that raises covers the page; this is about the player, not Blink.
  await page.route('**/api/auth/status', (route) => json(route, { state: 'connected' }))
  await page.route('**/api/liveview/**', async (route) => {
    const path = appPathname(route.request().url())
    const post = route.request().method() === 'POST'
    if (path === '/api/liveview/cameras') return json(route, { cameras: ['Front Door', 'Garage'] })
    if (path === '/api/liveview/status') {
      return json(route, active ? { active: true, ...active, state: 'live' } : { active: false })
    }
    if (post && path === '/api/liveview/start') {
      const camera = JSON.parse(route.request().postData() ?? '{}').camera as string
      active = { session_id: `session-${mock.started.length + 1}`, camera }
      mock.started.push(active.session_id)
      startedAt.set(active.session_id, Date.now())
      mock.calls.push([path, camera])
      return json(route, { active: true, ...active, state: 'live' })
    }
    if (post && path === '/api/liveview/stop') {
      mock.calls.push([path, route.request().postData() ?? ''])
      active = null
      return json(route, { ok: true })
    }
    if (post && path === '/api/liveview/heartbeat') return json(route, { ok: true })
    const media = /^\/api\/liveview\/hls\/([^/]+)\/([^/]+)$/.exec(path)
    if (!media) return route.fallback()
    const [, session, name] = media
    mock.requests.push([session, name])
    const forced = mock.failOnce.get(name)
    if (forced) {
      mock.failOnce.delete(name)
      return route.fulfill({ status: forced, body: 'mocked failure' })
    }
    if (name === 'stream.m3u8') {
      if (mock.playlistStatus.value !== 200) {
        return route.fulfill({ status: mock.playlistStatus.value, body: 'mocked failure' })
      }
      const elapsed = Date.now() - (startedAt.get(session) ?? Date.now())
      return route.fulfill({
        status: 200,
        contentType: 'application/vnd.apple.mpegurl',
        body: livePlaylist(hls, 2 + Math.floor(elapsed / SEGMENT_MS)),
      })
    }
    const file = hls.files.get(name)
    if (!file) return route.fulfill({ status: 404, body: 'no such file' })
    return route.fulfill({ status: 200, contentType: file.type, body: file.body })
  })
  return mock
}

/** Collects CSP violations the page reports, so a blocked worker or blob is a failure. */
async function recordCspViolations(page: Page) {
  await page.addInitScript(() => {
    const seen: string[] = []
    ;(window as unknown as { __csp: string[] }).__csp = seen
    document.addEventListener('securitypolicyviolation', (e) => seen.push(`${e.violatedDirective} ${e.blockedURI}`))
  })
  return () => page.evaluate(() => (window as unknown as { __csp: string[] }).__csp)
}

// Made once per worker, the first time a test needs it (ffmpeg takes a moment).
let madeHls: HlsFiles | undefined
const hlsStream = () => (madeHls ??= makeHls(10))

async function openLiveView(page: Page) {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="liveview"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="liveview"]')
}

const player = (page: Page) => page.locator('#page-liveview hlsjs-video')
const position = (page: Page) => player(page).evaluate((el: HTMLVideoElement) => el.currentTime)

test('a live stream plays through hls.js and keeps advancing as the playlist grows', async ({ page }) => {
  const violations = await recordCspViolations(page)
  const mock = await mockLiveView(page, hlsStream())
  await openLiveView(page)
  await page.getByRole('button', { name: 'Front Door', exact: true }).click()

  // The playlist is on screen as a blob: hls.js feeds the element through MediaSource.
  await expect
    .poll(() => player(page).evaluate((el: HTMLVideoElement) => !el.paused && el.currentTime > 0.5), {
      timeout: 20_000,
    })
    .toBe(true)
  expect(await player(page).evaluate((el: HTMLVideoElement) => el.currentSrc)).toMatch(/^blob:/)
  // Past the two segments the first playlist held: it was fetched again and the
  // stream went on, rather than stalling at the end of what it started with.
  await expect.poll(() => position(page), { timeout: 20_000 }).toBeGreaterThan(5)
  expect(mock.requests.filter(([, name]) => name === 'stream.m3u8').length).toBeGreaterThan(2)
  expect(await violations()).toEqual([])
  await expect(page.locator('#page-liveview .status-banner')).toHaveCount(0)
})

test('Stop ends the session and nothing more is requested for it', async ({ page }) => {
  const mock = await mockLiveView(page, hlsStream())
  await openLiveView(page)
  await page.getByRole('button', { name: 'Front Door', exact: true }).click()
  await expect.poll(() => position(page), { timeout: 20_000 }).toBeGreaterThan(1)

  await page.getByRole('button', { name: '■ Stop' }).click()
  await expect(page.getByText('Select a camera above to start watching.')).toBeVisible()
  expect(mock.calls.some(([path]) => path === '/api/liveview/stop')).toBe(true)
  const after = mock.requests.length
  await page.waitForTimeout(SEGMENT_MS + 1000)
  expect(mock.requests.length).toBe(after)
})

test('picking another camera replaces the session and stops fetching the old one', async ({ page }) => {
  const mock = await mockLiveView(page, hlsStream())
  await openLiveView(page)
  await page.getByRole('button', { name: 'Front Door', exact: true }).click()
  await expect.poll(() => position(page), { timeout: 20_000 }).toBeGreaterThan(1)

  await page.getByRole('button', { name: 'Garage', exact: true }).click()
  await expect.poll(() => mock.started.length).toBe(2)
  expect(mock.calls.filter(([path]) => path === '/api/liveview/start').map(([, camera]) => camera)).toEqual([
    'Front Door',
    'Garage',
  ])
  // The new session's stream plays.
  await expect.poll(() => mock.requests.some(([session]) => session === 'session-2')).toBe(true)
  await expect
    .poll(() => player(page).evaluate((el: HTMLVideoElement) => !el.paused && el.currentTime > 0.5), {
      timeout: 20_000,
    })
    .toBe(true)
  // And the first one is no longer asked for.
  const before = mock.requests.filter(([session]) => session === 'session-1').length
  await page.waitForTimeout(SEGMENT_MS + 1000)
  expect(mock.requests.filter(([session]) => session === 'session-1').length).toBe(before)
})

test('leaving the tab stops the session, so the camera does not stay live behind another page', async ({ page }) => {
  const mock = await mockLiveView(page, hlsStream())
  await openLiveView(page)
  await page.getByRole('button', { name: 'Front Door', exact: true }).click()
  await expect.poll(() => position(page), { timeout: 20_000 }).toBeGreaterThan(1)

  await page.locator('.app-nav-tab[data-tab="library"]').click()
  await expect.poll(() => mock.calls.some(([path]) => path === '/api/liveview/stop')).toBe(true)
})

test('a playlist the server refuses is shown as an error, not a black picture', async ({ page }) => {
  const mock = await mockLiveView(page, hlsStream())
  mock.playlistStatus.value = 404
  await openLiveView(page)
  await page.getByRole('button', { name: 'Front Door', exact: true }).click()

  await expect(page.locator('#page-liveview .status-banner')).toBeVisible({ timeout: 30_000 })
  await expect(page.locator('#page-liveview .status-banner')).toContainText(/playback|stream|live view/i)
})

test('one failed segment request is retried and the stream goes on playing', async ({ page }) => {
  const mock = await mockLiveView(page, hlsStream())
  mock.failOnce.set('seg1.m4s', 500)
  await openLiveView(page)
  await page.getByRole('button', { name: 'Front Door', exact: true }).click()

  await expect.poll(() => position(page), { timeout: 30_000 }).toBeGreaterThan(4)
  expect(mock.requests.filter(([, name]) => name === 'seg1.m4s').length).toBeGreaterThanOrEqual(2)
  await expect(page.locator('#page-liveview .status-banner')).toHaveCount(0)
})

test("the player's own Mute button mutes and unmutes the live picture", async ({ page }) => {
  await mockLiveView(page, hlsStream())
  await openLiveView(page)
  await page.getByRole('button', { name: 'Front Door', exact: true }).click()
  await expect.poll(() => position(page), { timeout: 20_000 }).toBeGreaterThan(0.5)

  const box = (await page.locator('#page-liveview live-video-skin').boundingBox())!
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
  const muted = () => player(page).evaluate((el: HTMLVideoElement) => el.muted)
  const wasMuted = await muted()
  await page
    .locator('#page-liveview')
    .getByRole('button', { name: /^(Mute|Unmute)$/ })
    .click()
  await expect.poll(muted).toBe(!wasMuted)
  await page
    .locator('#page-liveview')
    .getByRole('button', { name: /^(Mute|Unmute)$/ })
    .click()
  await expect.poll(muted).toBe(wasMuted)
})

test.describe('Safari', () => {
  // WebKit plays an HLS playlist itself, so the page hands it the playlist URL
  // directly; every other browser goes through hls.js (see preferPlayback).
  test.use({
    userAgent:
      'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15',
  })

  test('is given the playlist itself rather than an hls.js blob', async ({ page }) => {
    const mock = await mockLiveView(page, hlsStream())
    await openLiveView(page)
    await page.getByRole('button', { name: 'Front Door', exact: true }).click()

    await expect.poll(() => mock.requests.length, { timeout: 20_000 }).toBeGreaterThan(0)
    expect(await player(page).evaluate((el: HTMLVideoElement) => el.currentSrc)).toMatch(
      /\/api\/liveview\/hls\/session-1\/stream\.m3u8$/,
    )
  })
})
