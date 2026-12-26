import { test, expect } from './coverage-fixtures'
import type { Page, Route } from '@playwright/test'

// The seeded Biometrics tab has two enrolled people on a healthy install, so
// the notices a *struggling* install gets (no dependencies, recognition off,
// photos from another backend or another resolution), the singular wording of
// each, and every way a rename, a removal or a photo removal can go wrong are
// out of reach. This scripts the one list endpoint and the three that change
// it, and leaves everything else on the page real.

interface Photo {
  id: number
  name: string
  created_at: string
  approved: boolean
  has_thumbnail: boolean
  frame_width: number | null
  camera: string | null
  other_backend?: boolean
  warning: { unlike_others: boolean; also_matches: string } | null
}

function photo(id: number, name: string, overrides: Partial<Photo> = {}): Photo {
  return {
    id,
    name,
    created_at: '2026-01-01T00:00:00Z',
    approved: true,
    has_thumbnail: true,
    frame_width: 640,
    camera: 'Porch',
    warning: null,
    ...overrides,
  }
}

const BASE = {
  available: true,
  recognition_enabled: true,
  analysis_enabled: true,
  frame_width: 640,
  backend: 'facenet',
  backend_measured: true,
  remote_vision: false,
  models: null,
}

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

interface Fake {
  faces: Photo[]
  patch?: (body: Record<string, unknown>) => number
  failList?: boolean
  calls: string[]
}

async function fakeFaces(page: Page, extra: Record<string, unknown>, faces: Photo[]): Promise<Fake> {
  const fake: Fake = { faces, calls: [] }
  await page.route(/\/api\/ai\/faces(\?.*)?$/, (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    if (fake.failList) return route.fulfill({ status: 500, body: '' })
    return json(route, { ...BASE, ...extra, faces: fake.faces })
  })
  await page.route(/\/api\/ai\/faces\/people$/, (route) => {
    const method = route.request().method()
    const body = route.request().postDataJSON() as Record<string, unknown>
    fake.calls.push(`${method} ${JSON.stringify(body)}`)
    const status = fake.patch?.(body) ?? 200
    if (status >= 400) return json(route, { error: 'The add-on said no.' }, status)
    if (method === 'DELETE') fake.faces = fake.faces.filter((p) => p.name !== body.name)
    return json(route, { ok: true })
  })
  await page.route(/\/api\/ai\/faces\/\d+$/, (route) => {
    fake.calls.push(`${route.request().method()} ${route.request().url().split('/').pop()}`)
    const id = Number(route.request().url().split('/').pop())
    fake.faces = fake.faces.filter((p) => p.id !== id)
    return json(route, { ok: true })
  })
  await page.route(/\/api\/ai\/faces\/thumbs\//, (route) => route.fulfill({ status: 404, body: '' }))
  return fake
}

async function openBiometrics(page: Page) {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="biometrics"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="biometrics"]')
}

const banner = (page: Page, text: string | RegExp) => page.locator('.status-banner', { hasText: text })

test('a system without the face dependencies says so and cannot start a search', async ({ page }) => {
  await fakeFaces(page, { available: false }, [])
  // The tab is not offered at all on such a system, so reach it as a kiosk card would.
  await page.goto('/?kiosk=1&tab=biometrics')
  await expect(banner(page, 'dependencies are not available')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Find faces' }).first()).toBeDisabled()
})

test('recognition switched off, and analysis not configured, are each named', async ({ page }) => {
  const fake = await fakeFaces(page, { recognition_enabled: false }, [])
  await openBiometrics(page)
  await expect(banner(page, 'Face recognition is switched off')).toBeVisible()
  await expect(banner(page, 'which isn')).toHaveCount(0)

  fake.faces = []
  await page.unroute(/\/api\/ai\/faces(\?.*)?$/)
  await fakeFaces(page, { analysis_enabled: false }, [])
  await openBiometrics(page)
  await expect(banner(page, "which isn't configured")).toBeVisible()
})

test('a model failure with no detail and no retry says only that nothing is examined', async ({ page }) => {
  await fakeFaces(
    page,
    { models: { stage: 'face recognition', state: 'failed', detail: '', permanent: false, retry_in: null } },
    [],
  )
  await openBiometrics(page)
  const notice = banner(page, 'could not be loaded')
  await expect(notice).toBeVisible()
  await expect(notice).not.toContainText('tries again')
  await expect(notice).not.toContainText('Waiting will not fix this')
})

test('the unmeasured OpenCV backend and an off-device detector are each disclosed', async ({ page }) => {
  await fakeFaces(page, { backend: 'opencv', backend_measured: false, remote_vision: true }, [])
  await openBiometrics(page)
  await expect(banner(page, 'experimental OpenCV backend')).toBeVisible()
  await expect(page.locator('.privacy-banner')).toContainText('uploaded to it')
})

test('one photo from another backend, another resolution and an earlier version each get a singular notice', async ({
  page,
}) => {
  await fakeFaces(page, {}, [
    photo(1, 'Alex', { other_backend: true }),
    photo(2, 'Blake', { frame_width: 480 }),
    photo(3, 'Casey', { has_thumbnail: false, frame_width: null, camera: null }),
  ])
  await openBiometrics(page)
  await expect(banner(page, 'was enrolled with the other')).toContainText('1 photo was enrolled')
  await expect(banner(page, 'captured at a different')).toContainText('1 photo was captured')
  await expect(banner(page, 'earlier version')).toContainText('1 person was enrolled')
  await expect(page.locator('.approved-summary')).toContainText('3 of 3 enrolled people are approved')
})

test('several photos from another backend, another resolution and an earlier version get plural notices', async ({
  page,
}) => {
  await fakeFaces(page, {}, [
    photo(1, 'Alex', { other_backend: true }),
    photo(2, 'Alex', { other_backend: true }),
    photo(3, 'Blake', { frame_width: 480 }),
    photo(4, 'Blake', { frame_width: 960 }),
    photo(5, 'Casey', { has_thumbnail: false, frame_width: null, camera: null }),
    photo(6, 'Drew', { has_thumbnail: false, frame_width: null, camera: null }),
  ])
  await openBiometrics(page)
  await expect(
    banner(page, 'was enrolled with the other').or(banner(page, 'were enrolled with the other')),
  ).toContainText('2 photos were enrolled')
  await expect(banner(page, 'captured at a different')).toContainText('2 photos were captured')
  await expect(banner(page, 'earlier version')).toContainText('2 people were enrolled')
})

test('one enrolled person who is not approved reads as one person and none approved', async ({ page }) => {
  await fakeFaces(page, {}, [photo(1, 'Alex', { approved: false })])
  await openBiometrics(page)
  await expect(page.locator('.approved-summary')).toContainText('0 of 1 enrolled person is approved')
})

test('a list that cannot be loaded says so', async ({ page }) => {
  const fake = await fakeFaces(page, {}, [])
  fake.failList = true
  await openBiometrics(page)
  await expect(page.getByText("Couldn't load enrolled people.")).toBeVisible()
})

test('renaming rejects a blank name, ignores the same name, and reports a refusal', async ({ page }) => {
  const fake = await fakeFaces(page, {}, [photo(1, 'Alex')])
  fake.patch = () => 400
  await openBiometrics(page)
  const card = page.locator('.person-card', { hasText: 'Alex' })
  const rename = async (name: string) => {
    await card.getByRole('button', { name: 'Rename' }).click()
    await card.getByLabel('New name').fill(name)
    await card.getByRole('button', { name: 'Save' }).click()
  }

  await rename('   ')
  await expect(page.getByText('Name cannot be empty')).toBeVisible()
  await rename('Alex')
  expect(fake.calls).toHaveLength(0)
  await rename('Alexander')
  await expect(page.getByText('Failed to rename: The add-on said no.')).toBeVisible()
})

test('renaming to a name already enrolled offers to merge, and a decline changes nothing', async ({ page }) => {
  const fake = await fakeFaces(page, {}, [photo(1, 'Alex'), photo(2, 'Blake')])
  await openBiometrics(page)
  const card = page.locator('.person-card', { hasText: 'Blake' })
  const rename = async (name: string) => {
    await card.getByRole('button', { name: 'Rename' }).click()
    await card.getByLabel('New name').fill(name)
    await card.getByRole('button', { name: 'Save' }).click()
  }

  await rename('alex')
  await expect(page.getByText('"Alex" is already enrolled. Merge Blake\'s photos into theirs?')).toBeVisible()
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  expect(fake.calls).toHaveLength(0)

  await rename('alex')
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Merged into Alex')).toBeVisible()
  expect(fake.calls[0]).toContain('"new_name":"Alex"')
})

test('a plain rename says what the person is called now', async ({ page }) => {
  await fakeFaces(page, {}, [photo(1, 'Alex')])
  await openBiometrics(page)
  const card = page.locator('.person-card', { hasText: 'Alex' })
  await card.getByRole('button', { name: 'Rename' }).click()
  await card.getByLabel('New name').fill('Alexander')
  await card.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('Renamed to Alexander')).toBeVisible()
})

test('removing a person asks first, counts the photos, and a decline keeps them', async ({ page }) => {
  const fake = await fakeFaces(page, {}, [photo(1, 'Alex'), photo(2, 'Alex'), photo(3, 'Blake')])
  await openBiometrics(page)

  await page.locator('.person-card', { hasText: 'Alex' }).getByRole('button', { name: 'Remove' }).click()
  await expect(page.getByText('Remove "Alex" (2 photos) from Biometrics?')).toBeVisible()
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  expect(fake.calls).toHaveLength(0)

  await page.locator('.person-card', { hasText: 'Blake' }).getByRole('button', { name: 'Remove' }).click()
  await expect(page.getByText('Remove "Blake" (1 photo) from Biometrics?')).toBeVisible()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Removed Blake')).toBeVisible()
})

test('a photo can be removed from the dialog, and removing the last one removes the person', async ({ page }) => {
  const fake = await fakeFaces(page, {}, [photo(1, 'Alex'), photo(2, 'Alex')])
  await openBiometrics(page)
  await page.locator('.person-card', { hasText: 'Alex' }).getByRole('button', { name: 'Photos', exact: true }).click()
  const dialog = page.getByRole('dialog')

  await dialog.getByRole('button', { name: 'Remove photo' }).first().click()
  await expect(page.getByText('Remove this photo of Alex? This cannot be undone.')).toBeVisible()
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  expect(fake.calls).toHaveLength(0)

  await dialog.getByRole('button', { name: 'Remove photo' }).first().click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Photo removed')).toBeVisible()

  await dialog.getByRole('button', { name: 'Remove photo' }).click()
  await expect(page.getByText("This is Alex's only photo")).toBeVisible()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Removed Alex')).toBeVisible()
})
