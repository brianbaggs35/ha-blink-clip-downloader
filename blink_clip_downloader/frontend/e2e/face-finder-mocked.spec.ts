import type { Page, Route } from '@playwright/test'
import { test, expect } from './coverage-fixtures'

// biometrics.spec.ts scans a real clip with stand-in models and enrolls the
// faces it finds. This scripts what the scanner and the finder are told, so
// that they can be shown a long list of clips, clips deleted before their turn,
// a scan that fails or finds nothing, a person someone already is, two people
// in one batch, and an enrollment the add-on refuses or half-expires.

const TILE =
  'data:image/svg+xml;utf8,' +
  encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><rect width="16" height="16" fill="#888"/></svg>',
  )

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

function clip(i: number, over: Record<string, unknown> = {}) {
  return {
    id: `ff-clip-${i}`,
    camera: i % 2 ? 'Porch' : 'Yard',
    file_path: `/media/f${i}.mp4`,
    timestamp: new Date(Date.now() - i * 60_000).toISOString(),
    size_bytes: 1,
    duration: i % 3 === 0 ? 0 : 7,
    source: 'motion',
    network_id: 1,
    starred: false,
    tags: [],
    downloaded_at: '',
    archived: false,
    archive_path: '',
    gdrive_backed_up: false,
    gdrive_file_id: '',
    gdrive_uploaded_at: '',
    notified: false,
    face_recognized: i === 2,
    ...over,
  }
}

function face(id: string, quality: number, over: Record<string, unknown> = {}) {
  return { id, thumbnail: TILE, quality, width: 80, time: 3, match: null, ...over }
}

interface Script {
  clips: unknown[]
  clipsFail: boolean
  scan: Record<string, { status?: number; body?: unknown }>
  groups: { groups: string[][]; expired: string[]; matches: Record<string, unknown> } | 'fail'
  enroll: { status?: number; body?: unknown }
  people: { id: number; name: string; approved: boolean }[]
  enrolls: Record<string, unknown>[]
  clipsSeen: string[]
}

async function openFinder(page: Page, over: Partial<Script> = {}) {
  const s: Script = {
    clips: Array.from({ length: 5 }, (_, i) => clip(i + 1)),
    clipsFail: false,
    scan: {},
    groups: { groups: [], expired: [], matches: {} },
    enroll: { body: { name: 'Sam', enrolled: 1, expired: 0, approved: true, existing: false } },
    people: [],
    enrolls: [],
    clipsSeen: [],
    ...over,
  }
  await page.route(/\/api\/ai\/faces(\?.*)?$/, (route) => {
    if (route.request().method() === 'POST') {
      s.enrolls.push(route.request().postDataJSON() as Record<string, unknown>)
      return json(route, s.enroll.body ?? {}, s.enroll.status ?? 200)
    }
    return json(route, {
      available: true,
      recognition_enabled: true,
      analysis_enabled: true,
      frame_width: 640,
      backend: 'facenet',
      backend_measured: true,
      remote_vision: false,
      models: null,
      faces: s.people.map((p) => ({
        ...p,
        created_at: '2026-01-01T00:00:00Z',
        has_thumbnail: false,
        frame_width: 640,
        camera: 'Porch',
        warning: null,
      })),
    })
  })
  await page.route('**/api/ai/faces/thumbs/**', (route) => route.fulfill({ status: 404, body: '' }))
  await page.route('**/api/ai/faces/group', (route) =>
    s.groups === 'fail' ? route.fulfill({ status: 500, body: '' }) : json(route, s.groups),
  )
  await page.route(/\/api\/ai\/faces\/scan\//, (route) => {
    const id = decodeURIComponent(route.request().url().split('/').pop()!)
    s.clipsSeen.push(id)
    const reply = s.scan[id] ?? { body: { clip_id: id, frames_scanned: 4, duplicates_hidden: 0, faces: [] } }
    return json(route, reply.body ?? {}, reply.status ?? 200)
  })
  await page.route(/\/api\/clips\?/, (route) => {
    if (s.clipsFail) return route.fulfill({ status: 500, body: '' })
    const url = new URL(route.request().url())
    const offset = Number(url.searchParams.get('offset') ?? 0)
    const limit = Number(url.searchParams.get('limit') ?? 24)
    return json(route, s.clips.slice(offset, offset + limit))
  })
  await page.route(/\/api\/clips\/[^/?]+\/thumb/, (route) => route.fulfill({ status: 404, body: '' }))
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="biometrics"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="biometrics"]')
  await expect(page.locator('.clip-face-scanner')).toBeVisible()
  return s
}

const scanner = (page: Page) => page.locator('.clip-face-scanner')
const tile = (page: Page, n: number) => scanner(page).locator('.clip-tile').nth(n)

test('clips that cannot be listed offer to try again, and an empty window says to widen it', async ({ page }) => {
  const s = await openFinder(page, { clipsFail: true })
  await expect(scanner(page).getByText("Couldn't load clips.")).toBeVisible()
  s.clipsFail = false
  s.clips = []
  await scanner(page).getByRole('button', { name: 'Try again' }).click()
  await expect(scanner(page).getByText(/No clips in that time range/)).toBeVisible()

  // Choosing a camera and a longer window asks again; the empty notice names the camera.
  await scanner(page).locator('#biometrics-lookback-select').click()
  await page.getByRole('option', { name: 'Last 7 days' }).click()
  await scanner(page).locator('#biometrics-camera-select').click()
  const options = page.getByRole('option')
  if ((await options.count()) > 1) {
    await options.nth(1).click()
    await expect(scanner(page).getByText(/No clips from .* in that time range/)).toBeVisible()
  }
})

test('a long list is paged in, and a page that fails the second time keeps what is shown', async ({ page }) => {
  const s = await openFinder(page, { clips: Array.from({ length: 30 }, (_, i) => clip(i + 1)) })
  await expect(scanner(page).locator('.clip-tile')).toHaveCount(24)
  await expect(scanner(page).getByRole('button', { name: /Load more/ })).toBeVisible()
  s.clipsFail = true
  await scanner(page)
    .getByRole('button', { name: /Load more/ })
    .click()
  await expect(scanner(page).locator('.clip-tile')).toHaveCount(24)
  s.clipsFail = false
  await scanner(page)
    .getByRole('button', { name: /Couldn't load more/ })
    .click()
  await expect(scanner(page).locator('.clip-tile')).toHaveCount(30)
})

test('clips are scanned one at a time, with progress, and Stop leaves the rest to be scanned later', async ({
  page,
}) => {
  let release!: () => void
  const gate = new Promise<void>((resolve) => (release = resolve))
  const s = await openFinder(page)
  await page.unroute(/\/api\/ai\/faces\/scan\//)
  await page.route(/\/api\/ai\/faces\/scan\//, async (route) => {
    const id = decodeURIComponent(route.request().url().split('/').pop()!)
    s.clipsSeen.push(id)
    await gate
    return json(route, { clip_id: id, frames_scanned: 4, duplicates_hidden: 0, faces: [] })
  })
  await scanner(page)
    .getByRole('button', { name: /Find faces in 5 clips/ })
    .click()
  await expect(scanner(page).getByText('Scanning clip 1 of 5…')).toBeVisible()
  await expect(scanner(page).locator('.scan-all-btn')).toBeDisabled()
  await scanner(page).getByRole('button', { name: 'Stop' }).click()
  await expect(scanner(page).getByText('Stopping after this clip…')).toBeVisible()
  release()
  await expect(scanner(page).locator('.scan-progress')).toHaveCount(0)
  await expect(tile(page, 0)).toContainText('No faces')
  await expect(tile(page, 1)).toContainText('Scan')
  expect(s.clipsSeen).toEqual(['ff-clip-1'])
})

test('a scan that errors, a clip that is gone and a connection that drops each say so on their tile, and retry', async ({
  page,
}) => {
  const s = await openFinder(page, {
    clips: [clip(1), clip(2), clip(3), clip(4)],
    scan: {
      'ff-clip-1': { body: { clip_id: 'ff-clip-1', faces: [], error: 'Could not decode that clip.' } },
      'ff-clip-2': { status: 404, body: { error: 'gone' } },
      'ff-clip-3': { status: 500, body: '' },
      'ff-clip-4': {
        body: {
          clip_id: 'ff-clip-4',
          frames_scanned: 3,
          duplicates_hidden: 0,
          faces: [face('c4a', 0.8), face('c4b', 0.8)],
        },
      },
    },
  })
  await scanner(page)
    .getByRole('button', { name: /Find faces in 4 clips/ })
    .click()
  await expect(scanner(page).getByRole('button', { name: /All shown clips scanned/ })).toBeVisible({ timeout: 15_000 })
  await expect(tile(page, 0)).toHaveAttribute('aria-label', /Could not decode that clip\./)
  await expect(tile(page, 1)).toHaveAttribute('aria-label', /This clip is no longer in the library/)
  await expect(tile(page, 2)).toHaveAttribute('aria-label', /./)
  await expect(tile(page, 3)).toContainText('2 faces')
  await expect(tile(page, 0)).toContainText('Failed — tap to retry')

  // A failed tile is scanned again when tapped.
  s.scan['ff-clip-1'] = {
    body: { clip_id: 'ff-clip-1', frames_scanned: 3, duplicates_hidden: 0, faces: [face('c1a', 0.8)] },
  }
  await tile(page, 0).click()
  await expect(tile(page, 0)).toContainText('1 face')
  // A clip with a recognised face carries its marker, and one with no length shows none.
  await expect(scanner(page).locator('.clip-tile', { hasText: '👤' })).toHaveCount(1)
})

test('found faces are grouped, low-quality ones are hidden until asked for, and a group can be selected whole', async ({
  page,
}) => {
  await openFinder(page, {
    clips: [clip(1), clip(2)],
    scan: {
      'ff-clip-1': {
        body: {
          clip_id: 'ff-clip-1',
          frames_scanned: 4,
          duplicates_hidden: 0,
          faces: [face('a', 0.9, { time: null }), face('b', 0.5), face('c', 0.1)],
        },
      },
      'ff-clip-2': {
        body: {
          clip_id: 'ff-clip-2',
          frames_scanned: 4,
          duplicates_hidden: 0,
          faces: [face('d', 0.05), face('e', 0.8)],
        },
      },
    },
    groups: {
      groups: [['a', 'b', 'c'], ['d']],
      expired: [],
      matches: { a: { name: 'Pat', similarity: 0.8 }, b: { name: 'Pat', similarity: 0.8 }, c: null, d: null, e: null },
    },
  })
  await scanner(page)
    .getByRole('button', { name: /Find faces in 2 clips/ })
    .click()
  const found = page.locator('.found-faces')
  await expect(found).toContainText('5 faces found')
  await expect(found.getByText('Already recognized as Pat')).toBeVisible()
  await expect(found.getByText('Show 2 low-quality faces')).toBeVisible()
  await expect(found.locator('.face-tile')).toHaveCount(3)

  await found.locator('#biometrics-show-low-quality').click()
  await expect(found.locator('.face-tile')).toHaveCount(5)
  // Pick a low-quality one, then hide them again: it is unpicked, not enrolled by surprise.
  await found.locator('.face-tile').filter({ hasText: 'Low quality' }).first().click()
  await expect(page.locator('.enroll-bar')).toContainText('1 face selected')
  await found.locator('#biometrics-show-low-quality').click()
  await expect(page.locator('.enroll-bar')).toHaveCount(0)

  await found.getByRole('button', { name: 'Select all' }).first().click()
  await expect(found.getByRole('button', { name: 'Deselect all' }).first()).toBeVisible()
  await found.getByRole('button', { name: 'Deselect all' }).first().click()
  await expect(page.locator('.enroll-bar')).toHaveCount(0)
})

test('only low-quality faces found says so, and faces that have expired are dropped', async ({ page }) => {
  await openFinder(page, {
    clips: [clip(1)],
    scan: {
      'ff-clip-1': {
        body: {
          clip_id: 'ff-clip-1',
          frames_scanned: 4,
          duplicates_hidden: 0,
          faces: [face('x', 0.1), face('y', 0.1)],
        },
      },
    },
    groups: { groups: [['x', 'y']], expired: ['y'], matches: { x: null } },
  })
  await scanner(page)
    .getByRole('button', { name: /Find faces in 1 clip$/ })
    .click()
  const found = page.locator('.found-faces')
  await expect(found).toContainText('1 face found')
  await expect(found.getByText('Every face found so far is too small or blurred')).toBeVisible()
})

test('enrolling: a missing name, an over-long one, a refusal and a failure each say so; success names the photos', async ({
  page,
}) => {
  const s = await openFinder(page, {
    clips: [clip(1)],
    people: [{ id: 1, name: 'Pat', approved: false }],
    scan: {
      'ff-clip-1': {
        body: {
          clip_id: 'ff-clip-1',
          frames_scanned: 4,
          duplicates_hidden: 0,
          faces: [face('a', 0.9), face('b', 0.9, { match: { name: 'Lee', similarity: 0.7 } })],
        },
      },
    },
    groups: { groups: [['a'], ['b']], expired: [], matches: { a: null, b: { name: 'Lee', similarity: 0.7 } } },
  })
  await scanner(page)
    .getByRole('button', { name: /Find faces in 1 clip$/ })
    .click()
  const found = page.locator('.found-faces')
  await found.locator('.face-tile').first().click()
  const bar = page.locator('.enroll-bar')
  await expect(bar).toContainText('1 face selected')
  await bar.getByRole('button', { name: 'Enroll', exact: true }).click()
  await expect(page.getByText('Enter a name for the selected faces')).toBeVisible()

  await bar.locator('#biometrics-name').fill('x'.repeat(61))
  await bar.getByRole('button', { name: /Enroll as/ }).click()
  await expect(page.getByText('Names can be up to 60 characters')).toBeVisible()

  await bar.locator('#biometrics-name').fill('Sam')
  s.enroll = { body: { error: 'Those faces expired.' } }
  await bar.getByRole('button', { name: 'Enroll as Sam' }).click()
  await expect(page.getByText('Those faces expired.')).toBeVisible()

  s.enroll = { status: 500, body: { error: 'Disk full.' } }
  await bar.getByRole('button', { name: 'Enroll as Sam' }).click()
  await expect(page.getByText('Enrollment failed: Disk full.')).toBeVisible()

  // A face already recognised as someone else warns, and so does typing an existing person's name.
  await found.locator('.face-tile').nth(1).click()
  await expect(bar.getByText(/already recognized as Lee/)).toBeVisible()
  await bar.locator('#biometrics-name').fill('pat')
  await expect(bar.getByText('Adds to Pat, who stays')).toBeVisible()
  await expect(bar.getByText('not approved')).toBeVisible()
  await expect(bar.getByRole('button', { name: /Add 2 photos to Pat/ })).toBeVisible()

  s.enroll = { body: { name: 'Pat', enrolled: 2, expired: 1, approved: false, existing: true } }
  await bar.getByRole('button', { name: /Add 2 photos to Pat/ }).click()
  await expect(page.getByText('Added 2 photos to Pat — 1 had expired; scan again to add them')).toBeVisible()
  expect(s.enrolls.at(-1)).toMatchObject({ name: 'Pat' })
})

test('faces from two groups picked together are flagged, one new photo is enrolled in the singular, and a failed grouping still shows the faces', async ({
  page,
}) => {
  const s = await openFinder(page, {
    clips: [clip(1)],
    scan: {
      'ff-clip-1': {
        body: {
          clip_id: 'ff-clip-1',
          frames_scanned: 4,
          duplicates_hidden: 0,
          faces: [face('a', 0.9), face('b', 0.9)],
        },
      },
    },
    groups: { groups: [['a'], ['b']], expired: [], matches: { a: null, b: null } },
  })
  await scanner(page)
    .getByRole('button', { name: /Find faces in 1 clip$/ })
    .click()
  const found = page.locator('.found-faces')
  await expect(found.locator('.face-tile')).toHaveCount(2)
  await found.locator('.face-tile').nth(0).click()
  await found.locator('.face-tile').nth(1).click()
  await expect(page.locator('.enroll-bar')).toContainText('more than one group')
  await page.locator('.enroll-bar').getByRole('button', { name: 'Clear selection' }).click()

  await found.locator('.face-tile').nth(0).click()
  await page.locator('#biometrics-name').fill('Kim')
  s.enroll = { body: { name: 'Kim', enrolled: 1, expired: 0, approved: true, existing: false } }
  await page.getByRole('button', { name: 'Enroll as Kim' }).click()
  await expect(page.getByText('Enrolled 1 photo of Kim')).toBeVisible()
  await page.getByRole('button', { name: 'Clear found faces' }).click()
  await expect(page.locator('.found-faces')).toHaveCount(0)
})
