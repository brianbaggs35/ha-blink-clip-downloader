import type { Page, Request } from '@playwright/test'
import { appPathname, expect, test } from './coverage-fixtures'

// Each tab's code is fetched when the tab is first opened, the built files are
// kept by the browser, and a page nobody is looking at stops asking for data.

/** The names of the built scripts the page asks for, without their hashes. */
function collectScripts(page: Page): string[] {
  const scripts: string[] = []
  page.on('request', (request) => {
    const match = /\/assets\/(.+)-[\w-]{8}\.js$/.exec(new URL(request.url()).pathname)
    if (match) scripts.push(match[1])
  })
  return scripts
}

test("a tab's code is fetched when the tab is first opened, and may be kept", async ({ page }) => {
  const scripts = collectScripts(page)
  const index = await page.goto('/?tab=library')
  expect(index?.headers()['cache-control']).toBe('no-cache')
  await expect(page.locator('#page-library .clip-card').first()).toBeVisible()
  expect(scripts).not.toContain('LiveViewPage')
  // The player is its own file, fetched after the clips are on screen.
  expect(await index?.text()).not.toContain('ClipModal')
  await expect.poll(() => scripts).toContain('ClipModal')
  expect(scripts).not.toContain('LiveViewPage')

  const liveViewCode = page.waitForResponse(/\/assets\/LiveViewPage-[\w-]{8}\.js$/)
  await page.locator('[data-tab="liveview"]').click()
  expect((await liveViewCode).headers()['cache-control']).toBe('public, max-age=31536000, immutable')
  await expect(page.locator('#page-liveview h2')).toBeVisible()

  await page.locator('[data-tab="library"]').click()
  await page.locator('#page-library .clip-open').first().click()
  // Attached, not visible: a seeded clip has no video, and the player hides
  // itself once that is known. Its element being defined is what says it loaded.
  await expect(page.locator('.modal-bg.open video-player')).toBeAttached()
  await page.waitForFunction(() => customElements.get('video-player') !== undefined)
})

test('a tab whose code cannot be fetched offers to reload the page', async ({ page }) => {
  await page.goto('/?tab=library')
  await page.route('**/assets/StatusPage-*.js', (route) => route.abort())
  await page.locator('[data-tab="status"]').click()
  const problem = page.locator('#page-status [data-testid="chunk-error"]')
  await expect(problem).toContainText('could not be loaded')

  await page.unroute('**/assets/StatusPage-*.js')
  const reloaded = page.waitForEvent('load')
  await problem.getByRole('button', { name: 'Reload the page' }).click()
  await reloaded
  await page.locator('[data-tab="status"]').click()
  await expect(page.locator('#status-grid')).toBeVisible()
})

/** Hides or shows the page the way a browser does: the flag, then the event. */
async function setHidden(page: Page, hidden: boolean) {
  await page.evaluate((value) => {
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => value })
    document.dispatchEvent(new Event('visibilitychange'))
  }, hidden)
}

test('a hidden page stops polling and catches up when it is shown again', async ({ page }) => {
  await page.clock.install()
  await page.goto('/?tab=library')
  await expect(page.locator('#page-library .clip-card').first()).toBeVisible()
  await page.waitForLoadState('networkidle')

  const calls: string[] = []
  const record = (request: Request) => {
    const path = appPathname(request.url())
    if (request.resourceType() === 'fetch' && path.startsWith('/api/')) calls.push(path)
  }
  page.on('request', record)

  await setHidden(page, true)
  await page.clock.runFor(130_000)
  expect(calls).toEqual([])

  await setHidden(page, false)
  await expect.poll(() => calls).toContain('/api/auth/status')
  await expect.poll(() => calls).toContain('/api/stats')
})
