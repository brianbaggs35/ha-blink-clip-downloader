import { test, expect } from './coverage-fixtures'

// AppSidebar is global chrome — always mounted regardless of the active
// tab — so unlike every other spec file here, this isn't scoped to one tab.
test.beforeEach(async ({ page }) => {
  await page.goto('/?tab=library')
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
})

test('theme toggle switches the dark/light aria-label back and forth', async ({ page }) => {
  // With nothing picked the app follows the device, which these specs set to
  // dark (playwright.config.ts), so the toggle starts offering light.
  await expect(page.getByRole('button', { name: 'Switch to light theme' })).toBeVisible()

  await page.getByRole('button', { name: 'Switch to light theme' }).click()
  await expect(page.getByRole('button', { name: 'Switch to dark theme' })).toBeVisible()

  await page.getByRole('button', { name: 'Switch to dark theme' }).click()
  await expect(page.getByRole('button', { name: 'Switch to light theme' })).toBeVisible()
})

test('the structured security timeline is called Security Events, not Security', async ({ page }) => {
  // Renamed in 6.0.1 — "Security" sat one letter away from "Security Feed"
  // (the near-live snapshot grid) and said nothing about what it lists.
  // Only the label changed: the tab id stays `security`.
  const tab = page.locator('.app-nav-tab[data-tab="security"]')
  await expect(tab).toContainText('Security Events')
  await tab.click()
  await expect(page.locator('#page-security h2')).toHaveText('Security Events')
})

test('the help button opens the keyboard shortcuts overlay', async ({ page }) => {
  await page.getByRole('button', { name: 'Keyboard shortcuts' }).click()
  const overlay = page.locator('.modal-bg.open')
  await expect(overlay.locator('.modal-title')).toContainText('Keyboard Shortcuts')

  await overlay.locator('.modal-close').click()
  await expect(overlay).toHaveCount(0)
})

test('the About dialog shows the repo links', async ({ page }) => {
  await page.getByRole('button', { name: 'About this app' }).click()
  const dialog = page.getByRole('dialog', { name: 'About Blink Clips 6.3.0' })
  await expect(dialog).toContainText('Built by Brian Baggs.')
  await expect(dialog.getByRole('link', { name: /ha-blink-clip-downloader/ })).toBeVisible()
})

test('Refresh bumps the cross-tab refresh signal, and Sync triggers a real download-now call', async ({ page }) => {
  // No directly visible effect of its own (refresh.bump() just notifies
  // other components' watchers) — still exercises onRefreshClick for real,
  // and the Sync click below proves the page stayed fully interactive.
  await page.getByRole('button', { name: 'Refresh', exact: true }).click()

  await page.getByRole('button', { name: 'Sync', exact: true }).click()
  await expect(page.getByText('Download triggered — clips appear shortly')).toBeVisible()
})

// The three tests below exercise useKeyboardShortcuts.ts's global `?`/Esc
// handling directly via the keyboard, rather than the help button's own
// @click -- a separate code path (see the button test above, which never
// touches onKeydown at all).

test('the ? key opens the keyboard shortcuts overlay', async ({ page }) => {
  await page.keyboard.press('?')
  const overlay = page.locator('.modal-bg.open')
  await expect(overlay.locator('.modal-title')).toContainText('Keyboard Shortcuts')
})

test('the Escape key closes the keyboard shortcuts overlay', async ({ page }) => {
  await page.getByRole('button', { name: 'Keyboard shortcuts' }).click()
  const overlay = page.locator('.modal-bg.open')
  await expect(overlay.locator('.modal-title')).toContainText('Keyboard Shortcuts')

  await page.keyboard.press('Escape')
  await expect(page.locator('.modal-bg.open')).toHaveCount(0)
})

test('the connection badge shows Unknown while the first stats poll is still in flight', async ({ page }) => {
  // connSeverity/connLabel/connIcon's `connection.connected === null` branch
  // is the ref's initial value, before pollConnection()'s first getStats()
  // call resolves -- normally too fast for any test to observe, so this
  // delays that one response to make the transient state assertable. Never
  // resolved: the point is just to observe the transient state itself, not
  // the (already well-covered elsewhere) transition out of it.
  await page.route('**/api/stats', async () => {
    await new Promise(() => {})
  })

  await page.goto('/?tab=library')
  await expect(page.locator('.app-nav-conn-tag')).toContainText('Unknown')
})

test('enabling browser notifications shows a toast, and denied permission shows a different one', async ({
  page,
  context,
}) => {
  const toggle = page.getByRole('button', { name: 'Enable browser notifications' })

  // Headless Chromium auto-resolves a permission request with no explicit
  // grant to "denied" -- no CDP override needed for this branch.
  await toggle.click()
  await expect(page.getByText('Notification permission denied')).toBeVisible()
  await expect(toggle).toBeVisible()

  await context.grantPermissions(['notifications'])
  await toggle.click()
  await expect(page.getByText('Browser notifications enabled')).toBeVisible()
  const onToggle = page.getByRole('button', { name: 'Notifications on' })
  await expect(onToggle).toBeVisible()

  await onToggle.click()
  await expect(page.getByText('Notifications disabled')).toBeVisible()
  await expect(toggle).toBeVisible()
})

test('typing ? into a text field does not open the keyboard shortcuts overlay', async ({ page }) => {
  // onKeydown excludes INPUT/TEXTAREA/SELECT/contenteditable specifically so
  // a real '?' keystroke while filtering the Library search box (or the
  // Vehicles description, or any other text field) doesn't hijack it.
  // locator.press (unlike .fill, which sets the value directly with no real
  // keydown event) dispatches a genuine keydown on the focused element, so
  // this actually exercises the tagName guard rather than trivially passing.
  const search = page.locator('#search')
  await search.press('?')
  await expect(search).toHaveValue('?')
  await expect(page.locator('.modal-bg.open')).toHaveCount(0)
})

test('the sidebar collapses to icons, stays collapsed across a reload, and expands again', async ({ page }) => {
  // The collapsed state is a per-browser preference (localStorage), so the
  // reload below is the whole point: a toggle that forgets itself on every
  // page load is not a preference. Playwright gives each test its own
  // context, so nothing here leaks into another spec's expanded layout.
  const nav = page.locator('.app-nav')
  const libraryTab = page.locator('.app-nav-tab[data-tab="library"]')
  await expect(nav).not.toHaveClass(/collapsed/)
  await expect(libraryTab).toContainText('Library')

  await page.getByRole('button', { name: 'Collapse sidebar' }).click()
  await expect(nav).toHaveClass(/collapsed/)
  // Icon-only: the label is gone from the DOM, not merely hidden, and the
  // tab keeps a title so the icon is still identifiable.
  await expect(libraryTab).not.toContainText('Library')
  await expect(libraryTab).toHaveAttribute('title', 'Library')

  await page.reload()
  await expect(page.locator('.app-nav')).toHaveClass(/collapsed/)

  await page.getByRole('button', { name: 'Expand sidebar' }).click()
  await expect(page.locator('.app-nav')).not.toHaveClass(/collapsed/)
  await expect(page.locator('.app-nav-tab[data-tab="library"]')).toContainText('Library')
})

test('a theme choice survives a reload', async ({ page }) => {
  // Persisted through the localStorage wrapper that swallows a blocked or
  // unavailable store — so the round trip is worth asserting rather than
  // assuming, and a toggle that forgets itself is not a preference.
  await page.getByRole('button', { name: 'Switch to light theme' }).click()
  await expect(page.locator('body')).toHaveClass(/light/)

  await page.reload()
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
  await expect(page.locator('body')).toHaveClass(/light/)
  await expect(page.getByRole('button', { name: 'Switch to dark theme' })).toBeVisible()

  await page.getByRole('button', { name: 'Switch to dark theme' }).click()
  await expect(page.locator('body')).toHaveClass(/dark/)
})

test('a menu section closes, stays closed after a reload, and reopens', async ({ page }) => {
  const heading = page.getByRole('button', { name: 'Security', exact: true })
  const tab = page.locator('.app-nav-tab[data-tab="vehicles"]')
  await expect(tab).toBeVisible()

  await heading.click()
  await expect(heading).toHaveAttribute('aria-expanded', 'false')
  await expect(tab).toBeHidden()

  await page.reload()
  await expect(heading).toHaveAttribute('aria-expanded', 'false')
  await expect(tab).toBeHidden()

  // Icons only: there are no headings, so nothing may stay hidden.
  await page.getByTestId('nav-collapse-toggle').click()
  await expect(tab).toBeVisible()
  await expect(tab).toHaveAttribute('title', 'Vehicles')
  await page.getByTestId('nav-collapse-toggle').click()

  await heading.click()
  await expect(tab).toBeVisible()
})

test('on a tall enough screen the buttons stay in view while the links scroll', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  const sync = page.getByRole('button', { name: 'Sync', exact: true })
  await expect(sync).toBeInViewport({ ratio: 1 })

  const settings = page.locator('.app-nav-tab[data-tab="settings"]')
  await settings.scrollIntoViewIfNeeded()
  await settings.click()
  await expect(settings).toHaveClass(/active/)
  await expect(sync).toBeInViewport({ ratio: 1 })
})
