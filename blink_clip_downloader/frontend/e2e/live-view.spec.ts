import { execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { appPathname, test, expect } from './coverage-fixtures'

// Live View is otherwise entirely out of e2e reach — actually starting a
// session needs a real Blink live-stream feeding a real ffmpeg process,
// nothing this environment can fake convincingly. standalone_server.py
// wires in a real LiveViewManager with a fake get_camera whose
// init_livestream() always raises, which unlocks everything up to that
// point for real: the camera picker, selecting a camera, the "starting"
// state, and a genuine (not mocked) LiveViewError caught and surfaced as
// a toast, all through live_view.py's real _create_session code path.
test.beforeEach(async ({ page }) => {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="liveview"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="liveview"]')
})

test('lists every seeded camera and starts with no camera selected @standalone', async ({ page }) => {
  for (const camera of ['Front Door', 'Backyard', 'Garage']) {
    await expect(page.getByRole('button', { name: camera, exact: true })).toBeVisible()
  }
  await expect(page.getByText('Select a camera above to start watching.')).toBeVisible()
  await expect(page.getByRole('button', { name: '■ Stop' })).toHaveCount(0)
})

test('selecting a camera shows a starting placeholder, then a real error toast and resets to the picker @standalone', async ({
  page,
}) => {
  await page.getByRole('button', { name: 'Front Door', exact: true }).click()
  await expect(page.getByText('Starting live view…')).toBeVisible()

  await expect(page.getByText(/This camera does not support live view/)).toBeVisible()
  await expect(page.getByText('Select a camera above to start watching.')).toBeVisible()
  await expect(page.getByRole('button', { name: '■ Stop' })).toHaveCount(0)
})

test('selecting a different camera after a failed start attempts a fresh session for the new one @standalone', async ({
  page,
}) => {
  await page.getByRole('button', { name: 'Front Door', exact: true }).click()
  await expect(page.getByText(/This camera does not support live view/)).toBeVisible()

  await page.getByRole('button', { name: 'Backyard', exact: true }).click()
  await expect(page.getByText('Starting live view…')).toBeVisible()
  // .last(): toasts stack rather than replacing each other, so the first
  // camera's error toast is still showing — this asserts the *second*
  // attempt also produced its own real error, not just that the first
  // one's toast is (still) on screen.
  await expect(page.getByText(/This camera does not support live view/).last()).toBeVisible()
  await expect(page.getByText('Select a camera above to start watching.')).toBeVisible()
})

test('shows a toast when the camera list fails to load', async ({ page }) => {
  await page.route('**/api/liveview/cameras', (route) =>
    route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ error: 'mocked' }) }),
  )
  // beforeEach's own navigation already loaded cameras successfully before
  // this route existed -- Refresh (the shared refresh.tick LiveViewPage
  // also watches) is what re-runs loadCameras() against the now-mocked
  // endpoint, same trigger status.spec.ts/storage.spec.ts use for theirs.
  await page.getByRole('button', { name: 'Refresh', exact: true }).click()
  await expect(page.getByText('Failed to load cameras')).toBeVisible()
})

test('shows the no-cameras message when the account has none', async ({ page }) => {
  await page.route('**/api/liveview/cameras', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ cameras: [] }) }),
  )
  await page.getByRole('button', { name: 'Refresh', exact: true }).click()
  await expect(
    page.getByText('No cameras found — make sure Blink is connected and your account has at least one camera.'),
  ).toBeVisible()
})

test('adopts an already-active session on mount, without needing a camera click', async ({ page }) => {
  await page.route('**/api/liveview/**', async (route) => {
    const url = new URL(route.request().url())
    if (appPathname(url.toString()) === '/api/liveview/cameras') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ cameras: ['Front Door'] }),
      })
      return
    }
    if (appPathname(url.toString()) === '/api/liveview/status') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ active: true, session_id: 'already-running', camera: 'Front Door', state: 'live' }),
      })
      return
    }
    if (appPathname(url.toString()) === '/api/liveview/heartbeat' && route.request().method() === 'POST') {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true }) })
      return
    }
    if (appPathname(url.toString()).startsWith('/api/liveview/hls/')) {
      await route.fulfill({ status: 200, contentType: 'application/vnd.apple.mpegurl', body: '#EXTM3U\n' })
      return
    }
    await route.fallback()
  })

  // A fresh navigation (not just beforeEach's, which already happened
  // before these routes existed) so onMounted's own initial status check
  // -- not a later poll -- is what adopts this pre-existing session.
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="liveview"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="liveview"]')

  await expect(page.getByRole('button', { name: '■ Stop' })).toBeVisible()
  await expect(page.locator('#page-liveview .player-wrap')).not.toHaveClass(/video-hidden/)
})

test('shows a toast when stopping the live view session fails', async ({ page }) => {
  await page.route('**/api/liveview/**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const method = request.method()

    if (appPathname(url.toString()) === '/api/liveview/cameras') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ cameras: ['Front Door'] }),
      })
      return
    }
    if (appPathname(url.toString()) === '/api/liveview/status') {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ active: false }) })
      return
    }
    if (appPathname(url.toString()) === '/api/liveview/start' && method === 'POST') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ active: true, session_id: 'mock-session', camera: 'Front Door', state: 'live' }),
      })
      return
    }
    if (appPathname(url.toString()) === '/api/liveview/stop' && method === 'POST') {
      await route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ error: 'mocked' }) })
      return
    }
    if (appPathname(url.toString()) === '/api/liveview/heartbeat' && method === 'POST') {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true }) })
      return
    }
    if (appPathname(url.toString()).startsWith('/api/liveview/hls/')) {
      await route.fulfill({ status: 200, contentType: 'application/vnd.apple.mpegurl', body: '#EXTM3U\n' })
      return
    }
    await route.fallback()
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="liveview"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="liveview"]')
  await page.getByRole('button', { name: 'Front Door', exact: true }).click()
  await expect(page.getByRole('button', { name: '■ Stop' })).toBeVisible()

  // The component sets status to inactive locally before the backend call
  // even resolves (see stop() in LiveViewPage.vue), so the picker resets
  // either way -- the failure only shows up as this extra toast.
  await page.getByRole('button', { name: '■ Stop' }).click()
  await expect(page.getByText('Failed to stop live view')).toBeVisible()
})

test('renders and stops a mocked live session without a real Blink account', async ({ page }) => {
  let active = false
  await page.route('**/api/liveview/**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const method = request.method()

    if (appPathname(url.toString()) === '/api/liveview/cameras') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ cameras: ['Front Door'] }),
      })
      return
    }
    if (appPathname(url.toString()) === '/api/liveview/status') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(
          active
            ? { active: true, session_id: 'mock-session', camera: 'Front Door', state: 'live' }
            : { active: false },
        ),
      })
      return
    }
    if (appPathname(url.toString()) === '/api/liveview/start' && method === 'POST') {
      active = true
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ active: true, session_id: 'mock-session', camera: 'Front Door', state: 'live' }),
      })
      return
    }
    if (appPathname(url.toString()) === '/api/liveview/stop' && method === 'POST') {
      active = false
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ stopped: true }),
      })
      return
    }
    if (appPathname(url.toString()) === '/api/liveview/heartbeat' && method === 'POST') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ ok: true }),
      })
      return
    }
    if (appPathname(url.toString()).startsWith('/api/liveview/hls/')) {
      await route.fulfill({ status: 200, contentType: 'application/vnd.apple.mpegurl', body: '#EXTM3U\n' })
      return
    }
    await route.fallback()
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="liveview"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="liveview"]')
  await page.getByRole('button', { name: 'Front Door', exact: true }).click()

  await expect(page.getByRole('button', { name: '■ Stop' })).toBeVisible()
  await expect(page.locator('#page-liveview .player-wrap')).not.toHaveClass(/video-hidden/)
  await page.getByRole('button', { name: '■ Stop' }).click()
  await expect(page.getByText('Select a camera above to start watching.')).toBeVisible()
  await expect(page.getByRole('button', { name: '■ Stop' })).toHaveCount(0)
})

test('a session that starts out "starting" is picked up as soon as it goes live', async ({ page }) => {
  // Every other mocked test has /start answer "live" immediately, so the
  // starting -> live transition -- the one the status poll exists for, and
  // the reason it polls several times a second until it happens -- was
  // never exercised end to end. A Blink live view only runs about 30
  // seconds, so time spent not noticing is time the user does not get.
  let polls = 0
  const STILL_STARTING_POLLS = 3
  await page.route('**/api/liveview/**', async (route) => {
    const url = new URL(route.request().url())
    const method = route.request().method()
    const json = (body: unknown) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })

    if (appPathname(url.toString()) === '/api/liveview/cameras') return json({ cameras: ['Front Door'] })
    if (appPathname(url.toString()) === '/api/liveview/start' && method === 'POST') {
      return json({ active: true, session_id: 'slow-session', camera: 'Front Door', state: 'starting' })
    }
    if (appPathname(url.toString()) === '/api/liveview/status') {
      polls++
      return json({
        active: true,
        session_id: 'slow-session',
        camera: 'Front Door',
        state: polls > STILL_STARTING_POLLS ? 'live' : 'starting',
      })
    }
    if (appPathname(url.toString()) === '/api/liveview/heartbeat' && method === 'POST') return json({ ok: true })
    if (appPathname(url.toString()) === '/api/liveview/stop' && method === 'POST') return json({ stopped: true })
    if (appPathname(url.toString()).startsWith('/api/liveview/hls/')) {
      return route.fulfill({ status: 200, contentType: 'application/vnd.apple.mpegurl', body: '#EXTM3U\n' })
    }
    await route.fallback()
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="liveview"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="liveview"]')
  await page.getByRole('button', { name: 'Front Door', exact: true }).click()

  // Still starting: the placeholder is up and the player is not shown yet.
  await expect(page.getByText('Starting live view…')).toBeVisible()
  await expect(page.locator('#page-liveview .player-wrap')).toHaveClass(/video-hidden/)

  // It has to reach the player from polling alone, and quickly: four polls
  // at the slow 4s cadence would be 16s, well past this timeout.
  await expect(page.locator('#page-liveview .player-wrap')).not.toHaveClass(/video-hidden/, { timeout: 6000 })
  await expect(page.getByText('Starting live view…')).toHaveCount(0)
  expect(polls).toBeGreaterThan(STILL_STARTING_POLLS)

  await page.getByRole('button', { name: '■ Stop' }).click()
  await expect(page.getByText('Select a camera above to start watching.')).toBeVisible()
})

// Same "real backend for the reachable part, page.route() for the rest"
// approach as the mocked session above -- neither of these two scenarios
// (switching cameras mid-session; the server ending a session with an
// error) can happen against the fake get_camera that always fails to
// start in the first place.
test('switching cameras while a session is active tears down the old one and starts a fresh session', async ({
  page,
}) => {
  let currentCamera: string | null = null
  let sessionSeq = 0
  await page.route('**/api/liveview/**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const method = request.method()

    if (appPathname(url.toString()) === '/api/liveview/cameras') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ cameras: ['Front Door', 'Backyard'] }),
      })
      return
    }
    if (appPathname(url.toString()) === '/api/liveview/status') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(
          currentCamera
            ? { active: true, session_id: `mock-${sessionSeq}`, camera: currentCamera, state: 'live' }
            : { active: false },
        ),
      })
      return
    }
    if (appPathname(url.toString()) === '/api/liveview/start' && method === 'POST') {
      const body = request.postDataJSON() as { camera: string }
      currentCamera = body.camera
      sessionSeq++
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ active: true, session_id: `mock-${sessionSeq}`, camera: currentCamera, state: 'live' }),
      })
      return
    }
    if (appPathname(url.toString()) === '/api/liveview/stop' && method === 'POST') {
      currentCamera = null
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ stopped: true }) })
      return
    }
    if (appPathname(url.toString()) === '/api/liveview/heartbeat' && method === 'POST') {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true }) })
      return
    }
    if (appPathname(url.toString()).startsWith('/api/liveview/hls/')) {
      await route.fulfill({ status: 200, contentType: 'application/vnd.apple.mpegurl', body: '#EXTM3U\n' })
      return
    }
    await route.fallback()
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="liveview"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="liveview"]')

  await page.getByRole('button', { name: 'Front Door', exact: true }).click()
  await expect(page.getByRole('button', { name: '■ Stop' })).toBeVisible()
  await expect.poll(() => currentCamera).toBe('Front Door')
  const firstSessionSeq = sessionSeq

  await page.getByRole('button', { name: 'Backyard', exact: true }).click()
  await expect.poll(() => currentCamera).toBe('Backyard')
  expect(sessionSeq).toBeGreaterThan(firstSessionSeq)
  await expect(page.getByRole('button', { name: '■ Stop' })).toBeVisible()
})

test('the server ending a session with an error surfaces it and resets to the picker', async ({ page }) => {
  let sessionState: 'live' | 'error' | null = null
  let statusRequests = 0
  await page.route('**/api/liveview/**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const method = request.method()

    if (appPathname(url.toString()) === '/api/liveview/cameras') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ cameras: ['Front Door'] }),
      })
      return
    }
    if (appPathname(url.toString()) === '/api/liveview/status') {
      statusRequests += 1
      let body: unknown = { active: false }
      if (sessionState === 'live') {
        body = { active: true, session_id: 'mock-session', camera: 'Front Door', state: 'live' }
      } else if (sessionState === 'error') {
        // As the add-on reports it until it tears the session down.
        body = {
          active: true,
          session_id: 'mock-session',
          camera: 'Front Door',
          state: 'error',
          error: 'ffmpeg exited unexpectedly (simulated E2E error).',
        }
      }
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })
      return
    }
    if (appPathname(url.toString()) === '/api/liveview/start' && method === 'POST') {
      sessionState = 'live'
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ active: true, session_id: 'mock-session', camera: 'Front Door', state: 'live' }),
      })
      return
    }
    if (appPathname(url.toString()) === '/api/liveview/heartbeat' && method === 'POST') {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true }) })
      return
    }
    if (appPathname(url.toString()).startsWith('/api/liveview/hls/')) {
      await route.fulfill({ status: 200, contentType: 'application/vnd.apple.mpegurl', body: '#EXTM3U\n' })
      return
    }
    await route.fallback()
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="liveview"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="liveview"]')

  await page.getByRole('button', { name: 'Front Door', exact: true }).click()
  await expect(page.getByRole('button', { name: '■ Stop' })).toBeVisible()

  // The next 4s status poll (STATUS_POLL_INTERVAL_MS in LiveViewPage.vue)
  // picks up the server-reported error and tears the session down client-side.
  sessionState = 'error'
  await expect(page.getByText('ffmpeg exited unexpectedly (simulated E2E error).')).toBeVisible({ timeout: 6000 })
  await expect(page.getByText('Select a camera above to start watching.')).toBeVisible()
  await expect(page.getByRole('button', { name: '■ Stop' })).toHaveCount(0)

  // The ended session is not polled again, and the reason stays on screen.
  const polled = statusRequests
  await page.waitForTimeout(2000)
  expect(statusRequests).toBe(polled)
  await expect(page.getByText('ffmpeg exited unexpectedly (simulated E2E error).')).toBeVisible()
})

// What the stream is, not what plays it here: live_view.py writes an H.264
// MPEG-TS playlist, and the Chromium Playwright ships cannot decode H.264, so
// this serves a VP9 fragmented-MP4 HLS playlist made by ffmpeg instead. hls.js
// plays that in any Chromium, which is what makes it a real check that the page
// hands the playlist to the player (and the player to hls.js) and that frames
// come out the other end.
test('plays the session playlist through hls.js and clears the error banner once frames arrive', async ({ page }) => {
  const dir = mkdtempSync(join(tmpdir(), 'live-hls-'))
  execFileSync('ffmpeg', [
    ...['-y', '-loglevel', 'error', '-f', 'lavfi', '-i', 'testsrc=duration=8:size=320x180:rate=15'],
    ...['-c:v', 'libvpx-vp9', '-b:v', '150k', '-g', '15', '-f', 'hls', '-hls_time', '2'],
    ...['-hls_playlist_type', 'vod', '-hls_segment_type', 'fmp4', '-hls_fmp4_init_filename', 'init.mp4'],
    ...['-hls_segment_filename', join(dir, 'seg%d.m4s'), join(dir, 'index.m3u8')],
  ])
  const files = new Map([
    ['stream.m3u8', { type: 'application/vnd.apple.mpegurl', body: readFileSync(join(dir, 'index.m3u8')) }],
    ['init.mp4', { type: 'video/mp4', body: readFileSync(join(dir, 'init.mp4')) }],
    ...[0, 1, 2, 3].map(
      (n) => [`seg${n}.m4s`, { type: 'video/iso.segment', body: readFileSync(join(dir, `seg${n}.m4s`)) }] as const,
    ),
  ])
  const requested: string[] = []
  const session = { active: true, session_id: 'hls-session', camera: 'Front Door', state: 'live' }
  await page.route('**/api/liveview/**', async (route) => {
    const path = appPathname(route.request().url())
    const json = (body: unknown) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })
    if (path === '/api/liveview/cameras') return json({ cameras: ['Front Door'] })
    if (path === '/api/liveview/status') return json(session)
    if (path === '/api/liveview/start') return json(session)
    if (path === '/api/liveview/stop' || path === '/api/liveview/heartbeat') return json({ ok: true })
    const file = files.get(path.split('/').pop() ?? '')
    if (path.startsWith('/api/liveview/hls/hls-session/') && file) {
      requested.push(path.split('/').pop()!)
      return route.fulfill({ status: 200, contentType: file.type, body: file.body })
    }
    return route.fallback()
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="liveview"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="liveview"]')
  await page.getByRole('button', { name: 'Front Door', exact: true }).click()

  const video = page.locator('#page-liveview hlsjs-video')
  // Frames are actually decoded and shown...
  await expect
    .poll(() => video.evaluate((el) => (el as HTMLVideoElement).currentTime), { timeout: 15_000 })
    .toBeGreaterThan(0.5)
  await expect(page.locator('#page-liveview .player-wrap')).not.toHaveClass(/video-hidden/)
  // ...in a picture as wide as the player area (its height is capped at 62vh).
  // The player used to collapse to 0 x 0 inside that flex box while playing, so
  // the tab showed only black.
  const boxes = await page.locator('#page-liveview .player-area').evaluate((area) => {
    const inner = area.querySelector('hlsjs-video')!.shadowRoot!.querySelector('video')!
    const size = (el: Element) => {
      const { width, height } = el.getBoundingClientRect()
      return { width: Math.round(width), height: Math.round(height) }
    }
    return { area: size(area), picture: size(inner) }
  })
  expect(boxes.area.width).toBeGreaterThan(0)
  expect(boxes.picture.width).toBe(boxes.area.width)
  expect(boxes.picture.height).toBeGreaterThan(0)
  // ...from the playlist and segments the player fetched, with nothing
  // reported as wrong.
  expect(requested).toEqual(expect.arrayContaining(['stream.m3u8', 'init.mp4', 'seg0.m4s']))
  await expect(page.getByText(/Live view playback failed/)).toHaveCount(0)
})

// Switching away from a running stream to a camera that fails to start. The
// add-on stops the old session before it starts the new one, so it usually has
// nothing left; a request that never reached it leaves the old stream running.
for (const { title, reachesTheAddon } of [
  { title: 'a camera switch that fails goes back to the picker', reachesTheAddon: true },
  { title: 'a camera switch that never reaches the add-on keeps the old stream', reachesTheAddon: false },
]) {
  test(title, async ({ page }) => {
    let running = false
    await page.route('**/api/liveview/**', async (route) => {
      const request = route.request()
      const path = appPathname(request.url())
      const json = (body: unknown) =>
        route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })
      const session = { active: true, session_id: 'front-session', camera: 'Front Door', state: 'live' }

      if (path === '/api/liveview/cameras') return json({ cameras: ['Front Door', 'Backyard'] })
      if (path === '/api/liveview/status') return json(running ? session : { active: false })
      if (path === '/api/liveview/start') {
        if ((request.postDataJSON() as { camera: string }).camera === 'Front Door') {
          running = true
          return json(session)
        }
        if (!reachesTheAddon) return route.abort()
        running = false
        return route.fulfill({ status: 502, contentType: 'text/plain', body: 'Camera is offline' })
      }
      if (path === '/api/liveview/heartbeat') return json({ ok: true })
      if (path === '/api/liveview/stop') return json({ stopped: true })
      if (path.startsWith('/api/liveview/hls/')) {
        return route.fulfill({ status: 200, contentType: 'application/vnd.apple.mpegurl', body: '#EXTM3U\n' })
      }
      await route.fallback()
    })

    await page.goto('/?tab=library')
    await page.locator('.app-nav-tab[data-tab="liveview"]').click()
    const front = page.getByRole('button', { name: 'Front Door', exact: true })
    const stop = page.getByRole('button', { name: '■ Stop' })
    const player = page.locator('#page-liveview .player-wrap')
    await front.click()
    await expect(player).not.toHaveClass(/video-hidden/)

    await page.getByRole('button', { name: 'Backyard', exact: true }).click()

    if (reachesTheAddon) {
      await expect(page.getByText(/Camera is offline/)).toBeVisible()
      await expect(page.getByText('Select a camera above to start watching.')).toBeVisible()
      await expect(player).toHaveClass(/video-hidden/)
      await expect(stop).toHaveCount(0)
    } else {
      await expect(front).toHaveAttribute('aria-pressed', 'true')
      await expect(player).not.toHaveClass(/video-hidden/)
      await stop.click()
      await expect(page.getByText('Select a camera above to start watching.')).toBeVisible()
    }
  })
}

test('Stop takes the playback error off the page', async ({ page }) => {
  let active = false
  await page.route('**/api/liveview/**', async (route) => {
    const path = appPathname(route.request().url())
    const json = (body: unknown) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) })
    const live = { active: true, session_id: 'broken-stream', camera: 'Front Door', state: 'live' }
    if (path === '/api/liveview/cameras') return json({ cameras: ['Front Door'] })
    if (path === '/api/liveview/status') return json(active ? live : { active: false })
    if (path === '/api/liveview/start') {
      active = true
      return json(live)
    }
    if (path === '/api/liveview/stop') {
      active = false
      return json({ stopped: true })
    }
    if (path === '/api/liveview/heartbeat') return json({ ok: true })
    // The stream itself is not there, so the player reports an error.
    return route.fulfill({ status: 404, body: '' })
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="liveview"]').click()
  await page.getByRole('button', { name: 'Front Door', exact: true }).click()
  await page.locator('#page-liveview hlsjs-video').evaluate((video) => video.dispatchEvent(new Event('error')))
  const banner = page.locator('#page-liveview .status-banner')
  await expect(banner).toContainText('Live view playback failed')

  await page.getByRole('button', { name: '■ Stop' }).click()
  await expect(page.getByText('Select a camera above to start watching.')).toBeVisible()
  await expect(banner).toHaveCount(0)
})
