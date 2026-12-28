import type { Page, Route } from '@playwright/test'
import { test, expect } from './coverage-fixtures'

// security.spec.ts and security-verdicts.spec.ts serve whole rows. This serves
// the thin and the broken: a timeline with no list in it, a second page that
// repeats a row or fails or has no total, a row from yesterday, a timestamp no
// date can be made of, a clip whose evidence cannot be read or has none.

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

function row(i: number, over: Record<string, unknown> = {}) {
  return {
    id: i,
    clip_id: `tl-${i}`,
    camera: 'Driveway',
    event_type: 'loitering',
    severity: 'noteworthy',
    confidence: 0.7,
    risk_score: 30,
    evidence_quality: 0.6,
    detail: `Row ${i}`,
    subject_label: 'person',
    track_id: 1,
    asset_name: null,
    asset_type: null,
    start_offset: 0,
    end_offset: 3,
    evidence: {},
    clip_timestamp: new Date().toISOString(),
    file_path: `/share/${i}.mp4`,
    starred: false,
    archived: false,
    ai_suspicious: null,
    ai_confidence: null,
    ai_summary: '',
    risk_override_applied: false,
    face_bypass_applied: false,
    routine_visit_applied: false,
    ...over,
  }
}

interface Script {
  first: unknown
  more: { status?: number; body?: unknown }
  events: Record<string, { status?: number; body?: unknown }>
  offsets: number[]
}

async function openTimeline(page: Page, first: unknown, over: Partial<Script> = {}) {
  const s: Script = { first, more: {}, events: {}, offsets: [], ...over }
  await page.route('**/api/security/timeline**', (route) => {
    const offset = Number(new URL(route.request().url()).searchParams.get('offset') ?? 0)
    s.offsets.push(offset)
    if (offset === 0) return json(route, s.first)
    return json(route, s.more.body ?? {}, s.more.status ?? 200)
  })
  await page.route(/\/api\/security\/events\//, (route) => {
    const id = decodeURIComponent(route.request().url().split('/').pop()!)
    const reply = s.events[id] ?? { body: { events: [] } }
    return json(route, reply.body ?? {}, reply.status ?? 200)
  })
  await page.route(/\/api\/clips\/[^/?]+\/thumb/, (route) => route.fulfill({ status: 404, body: '' }))
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="security"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="security"]')
  return s
}

const timeline = (page: Page) => page.getByTestId('security-timeline')

test('a reply with no list in it is an empty timeline, not a broken page', async ({ page }) => {
  await openTimeline(page, {})
  await expect(page.getByText('No security events yet')).toBeVisible()
})

test('the second page drops a row it already had, tolerates no total, and a failed page keeps the list', async ({
  page,
}) => {
  const first = Array.from({ length: 50 }, (_, i) => row(i + 1))
  const s = await openTimeline(page, { events: first, total: 60 }, { more: { status: 500, body: {} } })
  await expect(timeline(page).locator('.security-row')).toHaveCount(50)
  await page.getByRole('button', { name: 'Load more' }).click()
  await expect(page.getByText('Failed to load more events')).toBeVisible()
  await expect(timeline(page).locator('.security-row')).toHaveCount(50)

  s.more = { body: { events: [row(50), row(51)] } }
  await page.getByRole('button', { name: 'Load more' }).click()
  await expect(timeline(page).locator('.security-row')).toHaveCount(51)
  await expect(page.getByText('Showing 51 of 51')).toBeVisible()

  s.more = { body: {} }
  expect(s.offsets.length).toBeGreaterThan(2)
})

test('rows from yesterday and from a timestamp that is not a date get their own headings', async ({ page }) => {
  const yesterday = new Date(Date.now() - 86_400_000).toISOString()
  const older = new Date(Date.now() - 5 * 86_400_000).toISOString()
  await openTimeline(page, {
    events: [
      row(1),
      row(2, { clip_timestamp: yesterday }),
      row(3, { clip_timestamp: older }),
      row(4, { clip_timestamp: 'not a date' }),
    ],
    total: 4,
  })
  const heads = timeline(page).locator('.security-day-head')
  await expect(heads.nth(0)).toContainText('Today')
  await expect(heads.nth(1)).toContainText('Yesterday')
  await expect(heads.nth(3)).toContainText('not a date')
  await expect(timeline(page).locator('.security-when').last()).toHaveText('not a date')
})

test("a clip's evidence that cannot be read says so, and one with none shows no scores", async ({ page }) => {
  await openTimeline(
    page,
    { events: [row(1), row(2)], total: 2 },
    { events: { 'tl-1': { status: 500, body: {} }, 'tl-2': { body: {} } } },
  )
  const rows = timeline(page).locator('.security-row')
  await rows.nth(0).getByRole('button', { name: 'Show evidence' }).click()
  await expect(rows.nth(0).getByText("Could not load this clip's security evidence.")).toBeVisible()
  await rows.nth(1).getByRole('button', { name: 'Show evidence' }).click()
  await expect(rows.nth(1).getByTestId('security-detail')).toBeVisible()
  await expect(rows.nth(1).locator('.security-detail-scores')).toHaveCount(0)
})
