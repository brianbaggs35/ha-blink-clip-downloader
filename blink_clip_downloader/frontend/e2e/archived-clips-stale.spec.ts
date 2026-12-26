import type { Page, Route } from '@playwright/test'
import { test, expect } from './coverage-fixtures'

// archived-clips-mocked.spec.ts scripts what the Archived Clips list is told.
// This one holds answers back, so that they arrive after the person has moved
// on: a filter changed, a panel closed, the list itself replaced.

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

const zip = (n: number) => `/share/archives/2025-${String(n).padStart(2, '0')}.zip`

function group(path: string, over: Record<string, unknown> = {}) {
  return { archive_path: path, clip_count: 1, total_size: 1000, latest_timestamp: '2025-06-01T09:00:00Z', ...over }
}

function clip(id: string, path: string, over: Record<string, unknown> = {}) {
  return {
    id,
    camera: 'Front Door',
    file_path: `${path}!/${id}.mp4`,
    timestamp: '2025-06-01T09:00:00Z',
    size_bytes: 1000,
    duration: 10,
    source: 'archive',
    starred: false,
    tags: [],
    gdrive_backed_up: false,
    notified: false,
    face_recognized: false,
    ...over,
  }
}

/** A gate a route waits on until the test opens it. */
function gate() {
  let open = () => {}
  const wait = new Promise<void>((resolve) => {
    open = resolve
  })
  return { wait, open: () => open() }
}

async function openStorage(page: Page) {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="storage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="storage"]')
}

const section = (page: Page) => page.locator('.archived-clips-section')
const header = (page: Page) => section(page).locator('.archive-panel-header').first()
const rows = (page: Page) => section(page).locator('.archive-clips-table-wrap tbody tr[data-p-index]')

test('a clip list that arrives after the filter changed is dropped, whether it worked or failed', async ({ page }) => {
  const path = zip(6)
  let held = gate()
  let failing = false
  const asked: string[] = []
  await page.route('**/api/storage/archives**', (route) => json(route, [group(path)]))
  await page.route('**/api/storage/archive-clips**', async (route) => {
    const query = new URL(route.request().url()).searchParams
    asked.push(query.get('camera') ?? '')
    const fail = failing
    await held.wait
    return fail ? route.fulfill({ status: 500, body: '' }) : json(route, { items: [clip('stale-1', path)], total: 1 })
  })
  await openStorage(page)

  for (const fail of [false, true]) {
    failing = fail
    held = gate()
    const before = asked.length
    await header(page).click()
    await expect.poll(() => asked.length).toBe(before + 1)
    const landed = page.waitForResponse('**/api/storage/archive-clips**')
    await section(page)
      .getByLabel('From date')
      .fill(fail ? '2025-02-01' : '2025-01-01')
    await expect(header(page)).toHaveAttribute('aria-expanded', 'false')
    held.open()
    await landed
    await expect(rows(page)).toHaveCount(0)
    await expect(section(page).getByText('Failed to load clips in this archive.')).toHaveCount(0)
  }
})

test('closing and reopening a panel while its clips load asks only once', async ({ page }) => {
  const path = zip(6)
  const held = gate()
  let asked = 0
  await page.route('**/api/storage/archives**', (route) => json(route, [group(path)]))
  await page.route('**/api/storage/archive-clips**', async (route) => {
    asked += 1
    await held.wait
    return json(route, { items: [clip('once-1', path)], total: 1 })
  })
  await openStorage(page)

  await header(page).click()
  await expect.poll(() => asked).toBe(1)
  await header(page).click()
  await expect(header(page)).toHaveAttribute('aria-expanded', 'false')
  await header(page).click()
  await expect(header(page)).toHaveAttribute('aria-expanded', 'true')
  held.open()
  await expect(rows(page)).toHaveCount(1)
  expect(asked).toBe(1)
})

test('a camera filter is sent for the clips too, and a page already seen is not asked for again', async ({ page }) => {
  const path = '/share/archives/2025-06.zip/'
  const asked: string[] = []
  await page.route('**/api/storage/archives**', (route) => json(route, [group(path, { clip_count: 60 })]))
  await page.route('**/api/storage/archive-clips**', (route) => {
    const query = new URL(route.request().url()).searchParams
    const offset = Number(query.get('offset'))
    asked.push(`${query.get('camera')} ${offset}`)
    return json(route, { items: [clip(`page-${offset}`, path)], total: 60 })
  })
  await openStorage(page)

  // A path that ends in a slash has no last part to show, so it is shown whole.
  await expect(section(page).locator('.archive-name')).toHaveText(path)

  await section(page).getByRole('combobox', { name: 'Filter by camera' }).click()
  await page.getByRole('option', { name: 'Front Door' }).click()
  await header(page).click()
  const pager = section(page).locator('.archive-clips-paginator')
  await pager.getByRole('button', { name: 'Page 2' }).click()
  await expect.poll(() => asked.length).toBe(2)
  await pager.getByRole('button', { name: 'Page 1' }).click()
  await expect(pager.getByRole('button', { name: 'Page 1' })).toHaveAttribute('aria-current', 'page')
  expect(asked).toEqual(['Front Door 0', 'Front Door 50'])
})

test('deleting the only archive on the last page steps back to the page before it', async ({ page }) => {
  let groups = Array.from({ length: 11 }, (_, i) => group(zip(i + 1)))
  await page.route('**/api/storage/archives**', (route) => json(route, groups))
  await page.route(/\/api\/storage\/archive\?/, (route) => {
    groups = groups.slice(0, 10)
    return json(route, { deleted: true, clips_deleted: 1, gdrive_deleted: 0 })
  })
  await openStorage(page)

  await section(page).locator('.archive-paginator').getByRole('button', { name: 'Page 2' }).click()
  await expect(section(page).locator('.archive-name')).toHaveText(['2025-11.zip'])
  await section(page).getByRole('button', { name: 'Delete archive' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(section(page).locator('.archive-name')).toHaveCount(10)
  await expect(section(page).locator('.archive-name').first()).toHaveText('2025-01.zip')
})

test('a clip deleted after its archive left the list changes nothing on screen', async ({ page }) => {
  const path = zip(6)
  const held = gate()
  let groups = [group(path)]
  await page.route('**/api/storage/archives**', (route) => json(route, groups))
  await page.route('**/api/storage/archive-clips**', (route) =>
    json(route, { items: [clip('late-1', path, { size_bytes: 0 })], total: 1 }),
  )
  await page.route('**/api/clips/late-1', async (route) => {
    if (route.request().method() !== 'DELETE') return route.fulfill({ status: 404, body: '' })
    await held.wait
    return json(route, { deleted: true, gdrive_deleted: null })
  })
  await openStorage(page)

  await header(page).click()
  await rows(page).first().getByRole('button', { name: 'Delete' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  groups = []
  await section(page).getByLabel('From date').fill('2025-01-01')
  await expect(section(page).getByText('No archives match these filters.')).toBeVisible()
  held.open()
  await expect(page.getByText('Clip deleted')).toBeVisible()
  await expect(section(page).getByText('No archives match these filters.')).toBeVisible()
})

test('an archive list that arrives after a newer one is dropped, whether it worked or failed', async ({ page }) => {
  let held = gate()
  let failing = false
  let asked = 0
  await page.route('**/api/storage/archives**', async (route) => {
    asked += 1
    const since = new URL(route.request().url()).searchParams.get('since') ?? ''
    if (!since.startsWith('2025-01')) return json(route, [group(zip(9))])
    const fail = failing
    await held.wait
    return fail ? route.fulfill({ status: 500, body: '' }) : json(route, [group(zip(1))])
  })
  await openStorage(page)
  await expect(section(page).locator('.archive-name')).toHaveText(['2025-09.zip'])

  for (const fail of [false, true]) {
    failing = fail
    held = gate()
    const before = asked
    await section(page).getByLabel('From date').fill('2025-01-01')
    await expect.poll(() => asked).toBe(before + 1)
    const landed = page.waitForResponse((r) => r.url().includes('since=2025-01'))
    await section(page).getByLabel('From date').fill('2025-03-01')
    await expect.poll(() => asked).toBe(before + 2)
    held.open()
    await landed
    await expect(section(page).locator('.archive-name')).toHaveText(['2025-09.zip'])
    await expect(section(page).getByText('Failed to load archived clips.')).toHaveCount(0)
  }
})
