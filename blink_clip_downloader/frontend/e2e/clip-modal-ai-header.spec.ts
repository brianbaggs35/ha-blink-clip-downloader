import type { Page, Route } from '@playwright/test'
import { test, expect } from './coverage-fixtures'

// The AI Analysis header of the clip modal is where a clip's verdict is read without
// opening the panel: a warning or a tick beside the title. It can only show what has
// been fetched, so the verdict is fetched as the clip opens (BCD-109). The model's
// answer is served directly (producing one for real needs a paid model).

const CLIP = 'e2e-clip-004'

function result(over: Record<string, unknown> = {}) {
  return {
    clip_id: CLIP,
    camera: 'Front Door',
    model: 'llava',
    is_suspicious: true,
    confidence: 0.82,
    summary: 'A person is standing at the driver door of the vehicle.',
    frame_count: 5,
    analyzed_at: '2026-01-05T10:00:00Z',
    response_text: '{"suspicious": true}',
    detected_objects: [],
    audio_labels: [],
    security_events: [],
    ...over,
  }
}

async function open(page: Page, answer: (route: Route) => Promise<void>) {
  await page.route('**/api/auth/status', (route) => route.fulfill({ json: { state: 'connected' } }))
  await page.route(`**/api/ai/results/${CLIP}`, answer)
  await page.goto('/')
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
  await page.locator(`.clip-card[data-id="${CLIP}"]`).click()
  const modal = page.locator('.modal-bg.open')
  await expect(modal.locator('.ai-panel-hdr')).toBeVisible()
  return modal
}

test.describe('the AI Analysis header of the clip modal', () => {
  test('flags a suspicious clip before the panel is opened', async ({ page }) => {
    const modal = await open(page, (route) => route.fulfill({ json: result() }))
    const glyph = modal.locator('.ai-panel-hdr [role="img"]')
    await expect(glyph).toHaveAttribute('aria-label', 'Flagged suspicious')
    await expect(glyph).toContainText('⚠')
    await expect(modal.locator('.ai-panel-body.open')).toHaveCount(0)
  })

  test('marks a clear clip', async ({ page }) => {
    const modal = await open(page, (route) => route.fulfill({ json: result({ is_suspicious: false }) }))
    const glyph = modal.locator('.ai-panel-hdr [role="img"]')
    await expect(glyph).toHaveAttribute('aria-label', 'Clear')
    await expect(glyph).toContainText('✓')
  })

  test('the verdict in the header is the one the opened panel shows', async ({ page }) => {
    const modal = await open(page, (route) => route.fulfill({ json: result() }))
    await expect(modal.locator('.ai-panel-hdr [role="img"]')).toBeVisible()
    await modal.locator('.ai-panel-hdr').click()
    await expect(modal.locator('.ai-panel-body.open')).toContainText('A person is standing at the driver door')
    await expect(modal.locator('.ai-panel-hdr [role="img"]')).toHaveAttribute('aria-label', 'Flagged suspicious')
  })

  test('shows no verdict for a clip with no analysis', async ({ page }) => {
    const modal = await open(page, (route) => route.fulfill({ json: null }))
    await modal.locator('.ai-panel-hdr').click()
    await expect(modal.locator('.ai-panel-body.open')).toContainText('Not analyzed yet')
    await expect(modal.locator('.ai-panel-hdr [role="img"]')).toHaveCount(0)
  })

  test('stays plain when the verdict cannot be fetched, and the panel says what went wrong', async ({ page }) => {
    const modal = await open(page, (route) => route.fulfill({ status: 500, json: { error: 'boom' } }))
    await expect(modal.locator('.ai-panel-hdr [role="img"]')).toHaveCount(0)
    await modal.locator('.ai-panel-hdr').click()
    await expect(modal.locator('.ai-panel-body.open')).toContainText('Failed to load analysis')
  })

  test('follows the clip when the next one is opened', async ({ page }) => {
    const asked: string[] = []
    await page.route('**/api/auth/status', (route) => route.fulfill({ json: { state: 'connected' } }))
    await page.route('**/api/ai/results/*', (route) => {
      const id = decodeURIComponent(route.request().url().split('/').pop() ?? '')
      asked.push(id)
      return route.fulfill({ json: result({ clip_id: id, is_suspicious: id === CLIP }) })
    })
    await page.goto('/')
    await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
    await page.locator(`.clip-card[data-id="${CLIP}"]`).click()
    const modal = page.locator('.modal-bg.open')
    const glyph = modal.locator('.ai-panel-hdr [role="img"]')
    await expect(glyph).toHaveAttribute('aria-label', 'Flagged suspicious')
    await modal.locator('.vid-nav-btn[title^="Next"]').click()
    await expect(glyph).toHaveAttribute('aria-label', 'Clear')
    expect(new Set(asked).size).toBeGreaterThan(1)
  })
})
