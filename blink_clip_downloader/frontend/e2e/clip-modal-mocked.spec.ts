import type { Page, Route } from '@playwright/test'
import { appPathname, test, expect } from './coverage-fixtures'

// library-modal.spec.ts and video-player.spec.ts drive the clip window on real
// clips. This scripts clips with details missing, ones that load slowly or not
// at all, and the Library's own answers around it.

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

function clip(id: string, over: Record<string, unknown> = {}) {
  return {
    id,
    camera: 'Mock Porch',
    file_path: `/media/${id}.mp4`,
    timestamp: new Date().toISOString(),
    size_bytes: 1_500_000,
    duration: 12,
    source: 'motion',
    starred: false,
    tags: [],
    downloaded_at: new Date().toISOString(),
    archived: false,
    archive_path: '',
    gdrive_backed_up: false,
    notified: false,
    face_recognized: false,
    ...over,
  }
}

interface Script {
  held: Record<string, ReturnType<typeof gate>>
  broken: Set<string>
}

async function library(page: Page, clips: Record<string, unknown>[], stats: Record<string, unknown> = {}) {
  const s: Script = { held: {}, broken: new Set() }
  await page.route('**/api/stats', (route) =>
    json(route, { connected: true, total_count: clips.length, starred_count: 1, ...stats }),
  )
  await page.route('**/api/ai/status', (route) => json(route, { enabled: false }))
  await page.route(/\/api\/clips\?/, (route) => json(route, clips))
  await page.route(
    (url) => /^\/api\/clips\/[^/]+(\/.*)?$/.test(appPathname(url.toString())),
    async (route) => {
      const [, id, rest] = /\/api\/clips\/([^/]+)(\/.*)?$/.exec(appPathname(route.request().url()))!
      if (rest === '/star') return json(route, { id, starred: true })
      if (rest) return route.fulfill({ status: 404, body: '' })
      const fail = s.broken.has(id)
      if (s.held[id]) await s.held[id].wait
      if (fail) return route.fulfill({ status: 500, body: '' })
      return json(
        route,
        clips.find((c) => c.id === id),
      )
    },
  )
  await page.goto('/?tab=library')
  return s
}

const modal = (page: Page) => page.locator('.modal-bg.open', { has: page.locator('.modal-title') })
const open = (page: Page, i: number) => page.locator('.clip-card').nth(i).click()
const meta = (page: Page) => modal(page).locator('.meta-grid')

test('a clip with details missing shows dashes, and can be unstarred, looped and left to end', async ({ page }) => {
  await library(page, [
    clip('bare', { duration: 0, size_bytes: 0, source: '', timestamp: '', tags: undefined, starred: true }),
    clip('other'),
  ])
  await open(page, 0)
  await expect(meta(page)).toContainText('Mock Porch')
  await expect(meta(page).getByText('—')).toHaveCount(3)

  await modal(page).getByRole('button', { name: '★ Starred' }).click()
  await expect(page.getByText('Unstarred')).toBeVisible()
  await modal(page).getByRole('button', { name: '☆ Star' }).click()
  await expect(page.getByText('Starred ★')).toBeVisible()

  await modal(page).getByRole('checkbox', { name: 'Loop' }).check()
  await expect(modal(page).locator('video')).toHaveJSProperty('loop', true)

  // Auto-play is off, so reaching the end stays on this clip.
  await modal(page)
    .locator('video')
    .evaluate((v) => v.dispatchEvent(new Event('ended')))
  await expect(meta(page).getByText('—')).toHaveCount(3)
})

test('a clip that answers after another was picked is dropped, whether it worked or failed', async ({ page }) => {
  const s = await library(page, [clip('first', { camera: 'First Cam' }), clip('second', { camera: 'Second Cam' })])
  for (const fail of [false, true]) {
    const slow = gate()
    s.held.first = slow
    if (fail) s.broken.add('first')
    await open(page, 0)
    // Nothing to copy until the clip's details are in.
    await modal(page).getByRole('button', { name: '📋 Path' }).click()
    await modal(page).locator('button[title="Next (↓)"]').click()
    await expect(meta(page)).toContainText('Second Cam')
    const landed = page.waitForResponse((r) => appPathname(r.url()) === '/api/clips/first')
    slow.open()
    await landed
    await expect(meta(page)).toContainText('Second Cam')
    await expect(page.getByText('Failed to load clip')).toHaveCount(0)
    await modal(page).getByRole('button', { name: 'Close' }).click()
    delete s.held.first
  }
})

test('a window closed before its clip arrives, and a clip that cannot be loaded', async ({ page }) => {
  const s = await library(page, [clip('slow'), clip('broken')])
  const slow = gate()
  s.held.slow = slow
  await open(page, 0)
  await page.keyboard.press('Escape')
  await expect(modal(page)).toHaveCount(0)
  slow.open()

  s.broken.add('broken')
  await open(page, 1)
  await expect(page.getByText('Failed to load clip')).toBeVisible()
})

test('the empty grid names the day, or says nothing about dates when none is picked', async ({ page }) => {
  await page.route('**/api/stats', (route) => json(route, { connected: true, total_count: 10 }))
  await page.route('**/api/activity**', (route) =>
    json(route, [{ date: '2026-03-04', camera: 'Mock Porch', count: 2 }]),
  )
  await page.route(/\/api\/clips\?/, (route) => json(route, []))
  await page.goto('/?tab=library')
  await page.locator('#date-range').click()
  await page.getByRole('option', { name: 'All time' }).click()
  await page.getByRole('checkbox', { name: 'Starred' }).first().check()
  await expect(page.getByText(/your library holds 10 clips/)).toBeVisible()
  await expect(page.getByText(/There are none/)).toHaveCount(0)

  await page.locator('.app-nav-tab[data-tab="status"]').click()
  await page.locator('.act-bar-wrap').first().click()
  await expect(page.getByText(/There are none on/)).toBeVisible()
})

test('a ZIP that cannot be made says so', async ({ page }) => {
  await library(page, [clip('a'), clip('b')])
  await page.route('**/api/clips/export**', (route) => route.fulfill({ status: 500, body: '' }))
  await page.locator('.clip-card').first().locator('.sel-check').click()
  await page.getByRole('button', { name: /ZIP/ }).click()
  await expect(page.getByText('ZIP export failed', { exact: true })).toBeVisible()
})

test('the recognized-only filter is dropped when face recognition turns out to be unavailable', async ({ page }) => {
  const slow = gate()
  await page.route('**/api/ai/faces', async (route) => {
    await slow.wait
    return json(route, { available: false, enrollments: [] })
  })
  const asked: string[] = []
  await library(page, [clip('a')])
  page.on('request', (r) => {
    if (appPathname(r.url()) === '/api/clips') asked.push(new URL(r.url()).searchParams.get('recognized') ?? '')
  })
  await page
    .getByRole('checkbox', { name: /Recognized/ })
    .first()
    .check()
  await expect.poll(() => asked.at(-1)).toBeTruthy()
  slow.open()
  await expect(page.getByRole('checkbox', { name: /Recognized/ })).toHaveCount(0)
  await expect.poll(() => asked.at(-1)).toBe('')
})
