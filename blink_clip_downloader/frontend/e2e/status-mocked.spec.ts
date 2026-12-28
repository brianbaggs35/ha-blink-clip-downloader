import type { Page, Route } from '@playwright/test'
import { test, expect } from './coverage-fixtures'

// status.spec.ts and status-sparse.spec.ts cover a settled install and a fresh
// one. This scripts a feed that has stopped, readings of zero, and answers
// that arrive after newer ones.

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

async function openStatus(page: Page) {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="status"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="status"]')
}

const content = (page: Page) => page.locator('#status-page-content')
const refresh = (page: Page) => page.locator('.app-nav-action-row button[title="Refresh"]')

test('a feed that has stopped is called out, and zero readings show as zero', async ({ page }) => {
  let stats: Record<string, unknown> = {
    connected: true,
    newest_clip_at: '2025-01-01T00:00:00Z',
    download_retries: { quiet_hours: 36 },
    disk: { used_bytes: 0, used_mb: 0, free_gb: 1, total_gb: 1, quota_bytes: 1000 },
  }
  await page.route('**/api/stats', (route) => json(route, stats))
  await page.route('**/api/cameras', (route) => json(route, [{ camera: 'Front Door' }]))
  await page.route('**/api/ai/status', (route) =>
    json(route, {
      enabled: true,
      ai_online: true,
      provider: 'ollama',
      model: '',
      queue: {},
      analysis_stats: {},
    }),
  )
  await openStatus(page)

  await expect(page.getByTestId('quiet-feed')).toContainText('for 36 hours')
  await expect(page.getByTestId('newest-clip').locator('.val')).toHaveClass(/warn/)
  await expect(content(page)).toContainText('0 clips — 0 today')
  await expect(content(page)).toContainText('Online')
  await expect(content(page)).not.toContainText('undefined')

  // Disconnected, an old clip is not a stopped feed; an unreadable date is none.
  stats = { connected: false, newest_clip_at: '2025-01-01T00:00:00Z' }
  await refresh(page).click()
  await expect(page.getByTestId('newest-clip').locator('.val')).not.toHaveClass(/warn/)
  stats = { connected: true, newest_clip_at: 'not a date' }
  await refresh(page).click()
  await expect(page.getByTestId('newest-clip')).toHaveCount(0)
})

test('an answer that arrives after a newer one is dropped, whether it worked or failed', async ({ page }) => {
  let held: ReturnType<typeof gate> | null = null
  let fail = false
  let total = 1
  let asked = 0
  await page.route('**/api/stats', async (route) => {
    asked += 1
    const answer = { connected: true, total_count: total }
    const failing = fail
    const wait = held
    held = null
    if (wait) await wait.wait
    return failing ? route.fulfill({ status: 500, body: '' }) : json(route, answer)
  })
  await openStatus(page)
  const count = content(page).locator('.status-row', { hasText: 'Total clips' }).locator('.val')
  await expect(count).toHaveText('1')

  for (const failing of [false, true]) {
    const slow = gate()
    held = slow
    fail = failing
    total = 2
    const before = asked
    await refresh(page).click()
    await expect.poll(() => asked).toBeGreaterThan(before)
    fail = false
    total = 3
    const landed = page.waitForResponse('**/api/stats')
    await refresh(page).click()
    await landed
    await expect(count).toHaveText('3')
    const late = page.waitForResponse('**/api/stats')
    slow.open()
    await late
    await expect(count).toHaveText('3')
    await expect(page.getByText('Failed to load status.')).toHaveCount(0)
  }
})
