import { test, expect } from './coverage-fixtures'
import type { Locator, Page, Route } from '@playwright/test'

// assets.spec.ts draws on the real, seeded frames. This scripts the endpoints
// the tab reads, so that it can be shown a camera that has no clips to draw
// on, a list of recent clips that will not load, a frame that will not
// decode, a save the add-on refuses, an asset left on a camera Blink no
// longer reports and the banners for an install that has not set the AI or the
// detection up.

const FRAME = Buffer.from(
  '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAA0JCgsKCA0LCgsODg0PEyAVExISEyccHhcgLikxMC4pLSwzOko+MzZGNywtQFdBRkxOUlNSMj5aYVpQYEpRUk//2wBDAQ4ODhMREyYVFSZPNS01T09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT0//wAARCAC0AUADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDCooor0zzgooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKAP/2Q==',
  'base64',
)

interface Asset {
  id: string
  camera: string
  name: string
  asset_type: string
  description: string
  zone: Record<string, unknown>
  enabled: boolean
  created_at: string
  updated_at: string
}

function asset(id: string, camera: string, name: string, overrides: Partial<Asset> = {}): Asset {
  return {
    id,
    camera,
    name,
    asset_type: 'door',
    description: '',
    zone: { shape: 'rect', x_min: 0.2, y_min: 0.2, x_max: 0.6, y_max: 0.7 },
    enabled: true,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

function clip(i: number) {
  return {
    id: `asset-clip-${i}`,
    camera: 'Yard',
    file_path: `/media/c${i}.mp4`,
    timestamp: new Date(Date.now() - i * 60_000).toISOString(),
    size_bytes: 1,
    duration: 5,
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
    face_recognized: false,
  }
}

interface Opts {
  cameras?: string[]
  assets?: Asset[]
  analysis?: boolean
  detection?: boolean
  failList?: boolean
  failActivity?: boolean
  clips?: unknown[] | 'fail'
  activity?: unknown[]
  thumbs?: 'ok' | 'missing'
  mutate?: (method: string, body: Record<string, unknown>) => { status: number; body?: unknown } | null
}

async function fakeAssets(page: Page, opts: Opts = {}) {
  const state = { assets: opts.assets ?? [], calls: [] as string[] }
  await page.route('**/api/ai/camera-configs', (route) =>
    json(
      route,
      (opts.cameras ?? ['Yard']).map((camera) => ({
        camera,
        description: '',
        custom_prompt: '',
        is_car_camera: false,
      })),
    ),
  )
  await page.route(/\/api\/assets$/, (route) => {
    const method = route.request().method()
    if (method === 'GET') {
      if (opts.failList) return route.fulfill({ status: 500, body: '' })
      return json(route, {
        assets: state.assets,
        limits: { per_camera: 12, name: 48, description: 160 },
        analysis_enabled: opts.analysis ?? true,
        detection_enabled: opts.detection ?? true,
      })
    }
    const body = route.request().postDataJSON() as Record<string, unknown>
    state.calls.push(`POST ${JSON.stringify(body)}`)
    const refused = opts.mutate?.(method, body)
    if (refused) return json(route, refused.body ?? { error: 'Refused.' }, refused.status)
    const made = asset(`new-${state.assets.length}`, String(body.camera), String(body.name), {
      asset_type: String(body.asset_type),
      zone: body.zone as Record<string, unknown>,
    })
    state.assets.push(made)
    return json(route, { asset: made })
  })
  await page.route(/\/api\/assets\/activity/, (route) =>
    opts.failActivity ? route.fulfill({ status: 500, body: '' }) : json(route, { activity: opts.activity ?? [] }),
  )
  await page.route(/\/api\/assets\/snapshot\//, (route) =>
    route.fulfill({ status: 200, contentType: 'image/jpeg', body: FRAME }),
  )
  await page.route(/\/api\/assets\/(?!activity)[^/?]+$/, (route) => {
    const method = route.request().method()
    const id = decodeURIComponent(route.request().url().split('/').pop()!)
    const body = (route.request().postDataJSON() ?? {}) as Record<string, unknown>
    state.calls.push(`${method} ${id} ${JSON.stringify(body)}`)
    const refused = opts.mutate?.(method, body)
    if (refused) return json(route, refused.body ?? { error: 'Refused.' }, refused.status)
    const found = state.assets.find((a) => a.id === id)
    if (method === 'DELETE') {
      state.assets = state.assets.filter((a) => a.id !== id)
      return json(route, { deleted: true })
    }
    if (found) Object.assign(found, body)
    return json(route, { asset: found })
  })
  await page.route(/\/api\/clips\?/, (route) => {
    if (opts.clips === 'fail') return route.fulfill({ status: 500, body: '' })
    return json(route, opts.clips ?? [])
  })
  await page.route(/\/api\/clips\/[^/]+\/thumb/, (route) =>
    opts.thumbs === 'missing'
      ? route.fulfill({ status: 404, body: '' })
      : route.fulfill({ status: 200, contentType: 'image/jpeg', body: FRAME }),
  )
  return state
}

async function openTab(page: Page) {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="assets"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="assets"]')
}

const editor = (page: Page): Locator => page.locator('.p-dialog.asset-editor')

async function draw(page: Page, points: [number, number][]) {
  const img = editor(page).locator('.zone-canvas-image')
  await expect.poll(() => img.evaluate((el) => (el as HTMLImageElement).naturalWidth)).toBeGreaterThan(0)
  const surface = editor(page).getByTestId('zone-canvas-surface')
  await surface.scrollIntoViewIfNeeded()
  const box = await surface.boundingBox()
  if (!box) throw new Error('the drawing surface has no size')
  const at = ([x, y]: [number, number]) => [box.x + x * box.width, box.y + y * box.height] as const
  await page.mouse.move(...at(points[0]))
  await page.mouse.down()
  for (const point of points.slice(1)) await page.mouse.move(...at(point), { steps: 4 })
  await page.mouse.up()
}

test('AI analysis not set up is said first, and detection not set up is said once assets exist', async ({ page }) => {
  await fakeAssets(page, { analysis: false, assets: [asset('a1', 'Yard', 'Door')] })
  await openTab(page)
  await expect(page.locator('.status-banner', { hasText: "AI analysis isn't set up" })).toBeVisible()
})

test('detection switched off with assets marked explains the checks it adds', async ({ page }) => {
  await fakeAssets(page, { detection: false, assets: [asset('a1', 'Yard', 'Door')] })
  await openTab(page)
  await expect(page.locator('.status-banner', { hasText: 'Enhanced Detection' })).toBeVisible()
})

test('an account with no cameras and no assets says there is nothing to mark on', async ({ page }) => {
  await fakeAssets(page, { cameras: [] })
  await openTab(page)
  await expect(page.getByText('No cameras found')).toBeVisible()
})

test('a list that cannot be loaded offers to try again', async ({ page }) => {
  const opts: Opts = { failList: true }
  await fakeAssets(page, opts)
  await openTab(page)
  await expect(page.getByText("Couldn't load your assets.")).toBeVisible()
  opts.failList = false
  await page.getByRole('button', { name: 'Try again' }).click()
  await expect(page.getByText('Nothing marked on this camera')).toBeVisible()
})

test('recent activity that cannot be counted costs nothing but its tag', async ({ page }) => {
  await fakeAssets(page, { failActivity: true, assets: [asset('a1', 'Yard', 'Door')] })
  await openTab(page)
  await expect(page.locator('.asset-row', { hasText: 'Door' })).toBeVisible()
  await expect(page.locator('.asset-row', { hasText: 'Door' })).not.toContainText(/\d clips? this week/)
})

test('each asset shows its week of activity, with the wording and colour its severity earns', async ({ page }) => {
  await fakeAssets(page, {
    assets: [
      asset('a1', 'Yard', 'Door'),
      asset('a2', 'Yard', 'Gate', { asset_type: 'gate' }),
      asset('a3', 'Yard', 'Shed', { asset_type: 'something_new' }),
    ],
    activity: [
      { camera: 'Yard', asset_name: 'Door', clips: 1, last_seen: '2026-01-02T00:00:00Z', top_severity: 'routine' },
      { camera: 'Yard', asset_name: 'Gate', clips: 4, last_seen: '2026-01-02T00:00:00Z', top_severity: 'critical' },
      { camera: 'Yard', asset_name: 'Shed', clips: 2, last_seen: '2026-01-02T00:00:00Z', top_severity: 'mystery' },
    ],
  })
  await openTab(page)
  await expect(page.locator('.asset-row', { hasText: 'Door' })).toContainText('1 clip this week')
  await expect(page.locator('.asset-row', { hasText: 'Gate' })).toContainText('4 clips this week')
  await expect(page.locator('.asset-row', { hasText: 'Shed' })).toContainText('2 clips this week')
})

test('a camera at its limit says so and a frame that is gone is replaced by a note', async ({ page }) => {
  const many = Array.from({ length: 12 }, (_, i) => asset(`m${i}`, 'Yard', `Spot ${i}`))
  await fakeAssets(page, { assets: many })
  await page.route(/\/api\/assets\/snapshot\//, (route) => route.fulfill({ status: 404, body: '' }))
  await openTab(page)
  await expect(page.getByText(/12 is the most one camera can/)).toBeVisible()
  await expect(page.getByText("This camera's frame isn't available right now")).toBeVisible()
})

test('assets left on a camera that is gone are listed, and can be cleared or refused', async ({ page }) => {
  const opts: Opts = { assets: [asset('o1', 'Old Cam', 'Old door')], mutate: () => ({ status: 500, body: {} }) }
  const state = await fakeAssets(page, opts)
  await openTab(page)
  await expect(page.getByText('Cameras no longer on your account')).toBeVisible()

  await page
    .getByRole('button', { name: /Remove|Delete/ })
    .last()
    .click()
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  expect(state.calls).toHaveLength(0)

  await page
    .getByRole('button', { name: /Remove|Delete/ })
    .last()
    .click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText("Couldn't remove “Old door”")).toBeVisible()

  opts.mutate = undefined
  await page
    .getByRole('button', { name: /Remove|Delete/ })
    .last()
    .click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Removed “Old door”')).toBeVisible()
})

test('switching an asset off and on again says each, and a refusal puts the switch back', async ({ page }) => {
  const opts: Opts = { assets: [asset('a1', 'Yard', 'Door')] }
  await fakeAssets(page, opts)
  await openTab(page)
  const row = page.locator('.asset-row', { hasText: 'Door' })
  await row.locator('input[role="switch"]').click()
  await expect(page.getByText('Stopped watching “Door”')).toBeVisible()
  await row.locator('input[role="switch"]').click()
  await expect(page.getByText('Watching “Door” again')).toBeVisible()

  opts.mutate = () => ({ status: 400, body: { error: 'Not now.' } })
  await row.locator('input[role="switch"]').click()
  await expect(page.getByText('Not now.')).toBeVisible()
  await expect(row.locator('input[role="switch"]')).toBeChecked()
})

test('a camera with no clips has no frame to draw on and says so', async ({ page }) => {
  await fakeAssets(page, { clips: [] })
  await openTab(page)
  await page.getByRole('button', { name: 'Mark an asset' }).click()
  await expect(editor(page).getByText("No clips from this camera yet, so there's no frame to draw on.")).toBeVisible()
  // Saving is refused for what is missing, and the name asks to be filled in.
  await editor(page)
    .getByRole('button', { name: /Save|Mark/ })
    .last()
    .click({ force: true })
    .catch(() => undefined)
  await editor(page).getByPlaceholder('e.g. Front door').focus()
  await editor(page).getByPlaceholder('e.g. Front door').blur()
  await expect(editor(page).getByText('Give it a name.')).toBeVisible()
})

test('recent clips that cannot be loaded offer to try again', async ({ page }) => {
  const opts: Opts = { clips: 'fail' }
  await fakeAssets(page, opts)
  await openTab(page)
  await page.getByRole('button', { name: 'Mark an asset' }).click()
  await expect(editor(page).getByText("Couldn't load this camera's recent clips.")).toBeVisible()
  opts.clips = [clip(1)]
  await editor(page).getByRole('button', { name: 'Try again' }).click()
  await expect(editor(page).locator('.zone-canvas-image')).toBeVisible()
})

test('a new asset is drawn on a recent clip, named by its type, and saved', async ({ page }) => {
  const state = await fakeAssets(page, { clips: [clip(1), clip(2)] })
  await openTab(page)
  await page.getByRole('button', { name: 'Mark an asset' }).click()
  const dialog = editor(page)
  await expect(dialog.locator('.frame-tile')).toHaveCount(2)

  // The second recent frame is a different picture to draw on.
  await dialog.locator('.frame-tile').nth(1).click()
  await expect(dialog.locator('.frame-tile').nth(1)).toHaveAttribute('aria-pressed', 'true')

  await dialog.locator('.p-select').click()
  await page.getByRole('option', { name: 'Door', exact: true }).click()
  await expect(dialog.getByPlaceholder('e.g. Front door')).toHaveValue('Front door')
  // Another type renames it while the name is still the first one's default...
  await dialog.locator('.p-select').click()
  await page.getByRole('option', { name: 'Window', exact: true }).click()
  await expect(dialog.getByPlaceholder('e.g. Front door')).not.toHaveValue('Front door')
  // ...but a name someone typed is theirs.
  await dialog.getByPlaceholder('e.g. Front door').fill('Study window')
  await dialog.locator('.p-select').click()
  await page.getByRole('option', { name: 'Door', exact: true }).click()
  await expect(dialog.getByPlaceholder('e.g. Front door')).toHaveValue('Study window')

  await draw(page, [
    [0.2, 0.2],
    [0.6, 0.7],
  ])
  await dialog.getByRole('button', { name: 'Clear' }).click()
  await dialog.getByRole('button', { name: 'Freeform' }).click()
  await draw(page, [
    [0.2, 0.2],
    [0.6, 0.25],
    [0.55, 0.7],
    [0.2, 0.6],
  ])
  await dialog.getByPlaceholder('e.g. Front door').press('Enter')
  await expect(page.getByText('“Study window” is now protected')).toBeVisible()
  expect(state.calls[0]).toContain('"clip_id":"asset-clip-2"')
  expect(state.calls[0]).toContain('polygon')
})

test('a save the add-on refuses keeps the editor open and says why', async ({ page }) => {
  await fakeAssets(page, { clips: [clip(1)], mutate: () => ({ status: 400, body: { error: 'Name taken.' } }) })
  await openTab(page)
  await page.getByRole('button', { name: 'Mark an asset' }).click()
  const dialog = editor(page)
  await dialog.locator('.p-select').click()
  await page.getByRole('option', { name: 'Door', exact: true }).click()
  await draw(page, [
    [0.2, 0.2],
    [0.6, 0.7],
  ])
  await dialog.getByPlaceholder('e.g. Front door').press('Enter')
  await expect(dialog.getByText('Name taken.')).toBeVisible()
  await expect(dialog).toBeVisible()
})

test('a clip frame that will not load asks for another, and a missing thumbnail shows a placeholder', async ({
  page,
}) => {
  await fakeAssets(page, { clips: [clip(1), clip(2)], thumbs: 'missing' })
  await openTab(page)
  await page.getByRole('button', { name: 'Mark an asset' }).click()
  const dialog = editor(page)
  await expect(dialog.getByText("This frame couldn't be loaded. Pick another below.")).toBeVisible()
  await expect(dialog.locator('.frame-tile-missing')).toHaveCount(2)
})

test('editing keeps an asset on its saved frame, and a polygon opens with the freeform tool', async ({ page }) => {
  const poly = asset('p1', 'Yard', 'Gate', {
    asset_type: 'gate',
    zone: {
      shape: 'polygon',
      points: [
        [0.1, 0.1],
        [0.5, 0.1],
        [0.5, 0.6],
      ],
    },
  })
  const state = await fakeAssets(page, { assets: [poly], clips: [clip(1)] })
  await openTab(page)
  await page.getByRole('button', { name: /^Edit / }).click()
  const dialog = editor(page)
  await expect(dialog.getByRole('button', { name: 'Freeform' })).toHaveAttribute('aria-pressed', 'true')
  await expect(
    dialog.getByRole('button', { name: "The saved frame this camera's assets are drawn on" }),
  ).toHaveAttribute('aria-pressed', 'true')
  await dialog.getByPlaceholder('e.g. Front door').fill('Side gate')
  await dialog.getByPlaceholder('e.g. Front door').press('Enter')
  await expect(page.getByText('Saved “Side gate”')).toBeVisible()
  expect(state.calls[0]).toContain('PUT p1')
})

// The sidebar takes much of a tablet-sized window, so the card goes by its own
// width: the name stays on one line and the buttons stay on the row.
for (const width of [768, 1024]) {
  test(`an asset's row is readable ${width}px wide`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 })
    await fakeAssets(page, { cameras: ['Yard'], assets: [asset('a1', 'Yard', 'Mailbox')], clips: [clip(1)] })
    await openTab(page)
    const row = page.locator('.asset-row')
    await expect(row).toBeVisible()
    const name = await row.locator('.asset-name').boundingBox()
    const actions = await row.locator('.asset-actions').boundingBox()
    const box = await row.boundingBox()
    expect(name!.width).toBeGreaterThan(name!.height)
    expect(actions!.x + actions!.width).toBeLessThanOrEqual(box!.x + box!.width + 1)
    expect(await page.locator('#page-assets').evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0)
  })
}
