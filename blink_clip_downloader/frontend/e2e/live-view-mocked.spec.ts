import type { Page, Route } from '@playwright/test'
import { appPathname, test, expect } from './coverage-fixtures'

// live-view-hls.spec.ts plays a real stream and live-view-races.spec.ts holds a
// start open. This scripts what is left: player errors and how often the same
// stream is tried again, answers that arrive after the person has moved on, and
// the tab being left while something is still on its way.

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

function gate() {
  let open = () => {}
  const wait = new Promise<void>((resolve) => {
    open = resolve
  })
  return { wait, open: () => open() }
}

interface Held {
  wait: Promise<void>
  open: () => void
}

interface Script {
  cameras: string[]
  status: Record<string, unknown>
  start: Record<string, unknown> | 'fail'
  stopFails: boolean
  hold: Partial<Record<'cameras' | 'status' | 'start' | 'stop', Held>>
  asked: Record<string, number>
}

const live = (id: string, camera = 'Front Door') => ({ active: true, session_id: id, camera, state: 'live' })

async function script(page: Page, over: Partial<Script> = {}) {
  const s: Script = {
    cameras: ['Front Door', 'Garage'],
    status: { active: false },
    start: live('one'),
    stopFails: false,
    hold: {},
    asked: {},
    ...over,
  }
  await page.route('**/api/auth/status', (route) => json(route, { state: 'connected' }))
  await page.route('**/api/liveview/**', async (route) => {
    const path = appPathname(route.request().url())
    const name = path.slice('/api/liveview/'.length)
    s.asked[name] = (s.asked[name] ?? 0) + 1
    // A playlist that never answers: the player is left waiting, so the only
    // errors it reports are the ones a test sends.
    if (name.startsWith('hls/')) return
    // What the answer is made of is fixed when the request arrives.
    const held = s.hold[name as keyof Script['hold']]
    const answer =
      name === 'cameras' ? { cameras: s.cameras } : name === 'status' ? s.status : name === 'start' ? s.start : null
    const failStop = s.stopFails
    if (held) await held.wait
    if (name === 'stop') return failStop ? route.fulfill({ status: 500, body: '' }) : json(route, { stopped: true })
    if (name === 'heartbeat') return json(route, { ok: true })
    if (answer === 'fail') return route.fulfill({ status: 500, body: 'no session' })
    return json(route, answer)
  })
  return s
}

async function openLiveView(page: Page) {
  await page.goto('/?tab=library')
  await tab(page, 'liveview')
}

async function tab(page: Page, name: string) {
  await page.locator(`.app-nav-tab[data-tab="${name}"]`).click()
  await page.waitForSelector(`.app-nav-tab.active[data-tab="${name}"]`)
}

const camera = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const stopButton = (page: Page) => page.getByRole('button', { name: '■ Stop' })
const refresh = (page: Page) => page.locator('.app-nav-action-row button[title="Refresh"]')
const banner = (page: Page) => page.locator('.liveview-page .status-banner')
const emit = (page: Page, event: string) =>
  page.locator('.liveview-page hlsjs-video').evaluate((el, type) => el.dispatchEvent(new Event(type)), event)

test('a stream that keeps failing is loaded again a few times, then left showing why', async ({ page }) => {
  await page.clock.install()
  const s = await script(page)
  await openLiveView(page)
  await camera(page, 'Front Door').click()
  await expect(stopButton(page)).toBeVisible()
  s.status = live('one')

  const toast = page.getByText('Live view playback error')
  await emit(page, 'error')
  await expect(banner(page)).toContainText('The stream could not be decoded by this browser.')
  await expect(toast).toHaveCount(1)
  // A second report before the retry is about a stream already dropped.
  await emit(page, 'error')
  await emit(page, 'playing')
  await expect(banner(page)).toHaveCount(0)

  for (let attempt = 0; attempt < 4; attempt++) {
    await emit(page, 'playing')
    await expect(banner(page)).toHaveCount(0)
    const answered = page.waitForResponse('**/api/liveview/status')
    await page.clock.runFor(4000)
    await (await answered).finished()
    // Heard only once the player has the stream to report on again.
    await expect
      .poll(async () => {
        await emit(page, 'error')
        return banner(page).count()
      })
      .toBe(1)
  }

  // Stopped, and late reports from the old stream start nothing.
  await emit(page, 'playing')
  await stopButton(page).click()
  await emit(page, 'error')
  await emit(page, 'loadedmetadata')
  await expect(banner(page)).toHaveCount(0)
})

test('a session that reports an error without saying why, and one with no id', async ({ page }) => {
  await page.clock.install()
  const s = await script(page, { start: { active: true, camera: 'Front Door', state: 'starting' } })
  await openLiveView(page)
  s.status = s.start as Record<string, unknown>
  await camera(page, 'Front Door').click()
  await expect(stopButton(page)).toBeVisible()
  await page.clock.runFor(15_000)
  expect(s.asked.heartbeat ?? 0).toBe(0)

  s.status = { active: true, camera: 'Front Door', state: 'error' }
  await page.clock.runFor(1000)
  await expect(banner(page)).toContainText('Live view stopped unexpectedly.')
})

test('a start that the server answers with nothing running leaves the picker', async ({ page }) => {
  await script(page, { start: { active: false } })
  await openLiveView(page)
  await camera(page, 'Garage').click()
  await expect(page.getByText('Select a camera above to start watching.')).toBeVisible()
  await expect(stopButton(page)).toHaveCount(0)
})

test('a status answer that arrives after Stop, or after another camera was picked, is dropped', async ({ page }) => {
  await page.clock.install()
  const s = await script(page, { status: { active: false } })
  await openLiveView(page)
  await camera(page, 'Front Door').click()
  await expect(stopButton(page)).toBeVisible()

  s.status = live('one')
  const poll = gate()
  s.hold.status = poll
  const before = s.asked.status ?? 0
  await page.clock.runFor(4000)
  await expect.poll(() => s.asked.status).toBe(before + 1)
  delete s.hold.status
  await stopButton(page).click()
  poll.open()
  await expect(stopButton(page)).toHaveCount(0)

  // The same after a start that failed: its status check is overtaken.
  s.start = 'fail'
  const check = gate()
  s.hold.status = check
  const asked = s.asked.status ?? 0
  await camera(page, 'Front Door').click()
  await expect.poll(() => s.asked.status).toBe(asked + 1)
  delete s.hold.status
  s.start = live('two', 'Garage')
  await camera(page, 'Garage').click()
  await expect(stopButton(page)).toBeVisible()
  check.open()
  await expect(stopButton(page)).toBeVisible()
})

test('a camera list that arrives late, or without the camera being started', async ({ page }) => {
  const s = await script(page)
  await openLiveView(page)
  await expect(camera(page, 'Garage')).toBeVisible()

  // An older list, or its failure, arriving after a newer one changes nothing.
  for (const fail of [false, true]) {
    const slow = gate()
    let held = false
    await page.route(
      '**/api/liveview/cameras',
      async (route) => {
        held = true
        await slow.wait
        return fail ? route.fulfill({ status: 500, body: '' }) : json(route, { cameras: ['Old Camera'] })
      },
      { times: 1 },
    )
    await refresh(page).click()
    await expect.poll(() => held).toBe(true)
    const landed = page.waitForResponse('**/api/liveview/cameras')
    await refresh(page).click()
    await landed
    const late = page.waitForResponse('**/api/liveview/cameras')
    slow.open()
    await late
    await expect(camera(page, 'Garage')).toBeVisible()
    await expect(page.getByText('Failed to load cameras')).toHaveCount(0)
  }

  // Refreshing while a camera is starting keeps it picked while it is listed.
  const start = gate()
  s.hold.start = start
  await camera(page, 'Front Door').click()
  await refresh(page).click()
  await expect(camera(page, 'Front Door')).toHaveAttribute('aria-pressed', 'true')
  s.cameras = ['Garage']
  await refresh(page).click()
  await expect(camera(page, 'Front Door')).toHaveCount(0)
  await expect(camera(page, 'Garage')).toHaveAttribute('aria-pressed', 'false')
  start.open()
})

test('leaving the tab before the cameras or the first status answer', async ({ page }) => {
  const s = await script(page)
  const cameras = gate()
  s.hold.cameras = cameras
  await openLiveView(page)
  await tab(page, 'status')
  let landed = page.waitForResponse('**/api/liveview/cameras')
  cameras.open()
  await landed
  expect(s.asked.status ?? 0).toBe(0)

  delete s.hold.cameras
  const status = gate()
  s.hold.status = status
  s.status = live('adopted')
  await tab(page, 'liveview')
  await expect.poll(() => s.asked.status).toBe(1)
  await tab(page, 'status')
  landed = page.waitForResponse('**/api/liveview/status')
  status.open()
  await landed
  expect(s.asked.stop ?? 0).toBe(0)
})

test('a session found already running that has errored is not adopted', async ({ page }) => {
  await script(page, {
    status: { active: true, session_id: 'broken', camera: 'Garage', state: 'error', error: 'ffmpeg gave up' },
  })
  await openLiveView(page)
  await expect(banner(page)).toContainText('ffmpeg gave up')
  await expect(stopButton(page)).toHaveCount(0)
})

test('coming back while the last session is still being stopped', async ({ page }) => {
  const s = await script(page)
  await openLiveView(page)

  for (const leaveAgain of [false, true]) {
    await camera(page, 'Front Door').click()
    await expect(stopButton(page)).toBeVisible()
    const stop = gate()
    s.hold.stop = stop
    await tab(page, 'status')
    const cameras = page.waitForResponse('**/api/liveview/cameras')
    await tab(page, 'liveview')
    await cameras
    const before = s.asked.status ?? 0
    if (leaveAgain) await tab(page, 'status')
    const landed = page.waitForResponse('**/api/liveview/stop')
    stop.open()
    await landed
    delete s.hold.stop
    if (!leaveAgain) await expect.poll(() => s.asked.status ?? 0).toBeGreaterThan(before)
    else expect(s.asked.status ?? 0).toBe(before)
  }
})

test('a stop that fails after the tab was left says nothing', async ({ page }) => {
  const s = await script(page, { stopFails: true })
  await openLiveView(page)
  await camera(page, 'Front Door').click()
  const stop = gate()
  s.hold.stop = stop
  await stopButton(page).click()
  await tab(page, 'status')
  const landed = page.waitForResponse('**/api/liveview/stop')
  stop.open()
  await landed
  await expect(page.getByText('Failed to stop live view')).toHaveCount(0)
})
