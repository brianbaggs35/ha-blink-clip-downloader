import type { Page, Route } from '@playwright/test'
import { test, expect } from './coverage-fixtures'

// auth.spec.ts signs in against the test server's two-factor stand-in. This
// scripts the answers it does not give: codes refused without a reason, a new
// code that cannot be asked for, a connection that drops, an error seen before,
// and a sign-in to the add-on itself that has run out.

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

interface Script {
  status: Record<string, unknown> | 'drop'
  submit: (route: Route) => Promise<void>
  newCode: (route: Route) => Promise<void>
  submits: number
}

async function openApp(page: Page, status: Record<string, unknown>) {
  const s: Script = {
    status,
    submit: (route) => json(route, { seq: 1 }),
    newCode: (route) => json(route, {}),
    submits: 0,
  }
  await page.clock.install()
  await page.route('**/api/auth/status', (route) => (s.status === 'drop' ? route.abort() : json(route, s.status)))
  await page.route('**/api/auth/2fa', (route) => {
    s.submits += 1
    return s.submit(route)
  })
  await page.route('**/api/auth/2fa/new-code', (route) => s.newCode(route))
  await page.goto('/?tab=library')
  return s
}

const modal = (page: Page) => page.locator('.modal-bg.open', { hasText: 'Two-Factor Authentication' })
const tick = (page: Page) => page.clock.runFor(3000)

test('a code prompt copes with refusals and dropped connections', async ({ page }) => {
  const s = await openApp(page, { state: 'needs_2fa' })
  const code = modal(page).locator('#two-fa-code')
  const verify = modal(page).getByRole('button', { name: /Verify|Submitted/ })
  const again = modal(page).getByRole('button', { name: 'Send a new code' })
  await expect(code).toBeFocused()

  // Only digits can be typed, and Enter sends them.
  await page.keyboard.type('12a3')
  const boxes = modal(page).locator('.two-fa-box')
  for (const [i, digit] of ['1', '2', '3', ''].entries()) await expect(boxes.nth(i)).toHaveValue(digit)
  await code.fill('111111')

  s.submit = (route) => route.abort()
  await code.press('Enter')
  await expect(modal(page)).toContainText('Network error — could not submit code.')

  s.submit = (route) => route.fulfill({ status: 409, body: 'Blink is not asking for a code' })
  await code.fill('111111')
  await verify.click()
  await expect(modal(page)).toContainText('Blink is not asking for a code')

  // Accepted with no number to wait for, then refused with no reason given.
  s.submit = (route) => route.fulfill({ status: 200, body: 'not json' })
  await code.fill('111111')
  await verify.click()
  await expect(modal(page)).toContainText('Code submitted — waiting for confirmation…')
  await expect(verify).toBeDisabled()
  const before = s.submits
  await code.press('Enter')
  expect(s.submits).toBe(before)

  s.status = { state: 'needs_2fa', two_fa_prompt: 2 }
  await tick(page)
  await expect(modal(page)).toContainText('Blink has sent a new code.')
  s.submit = (route) => json(route, { seq: 4 })
  await code.fill('111111')
  await verify.click()
  s.status = { state: 'needs_2fa', two_fa_prompt: 2, two_fa_result_seq: 4, two_fa_result_ok: false }
  await tick(page)
  await expect(modal(page)).toContainText('Incorrect verification code. Please try again.')
  await expect(verify).toBeEnabled()

  s.newCode = (route) => route.abort()
  await again.click()
  await expect(modal(page)).toContainText('Network error — could not ask for a new code.')

  s.newCode = (route) => route.fulfill({ status: 429, body: 'Wait before asking again' })
  await again.click()
  await expect(modal(page)).toContainText('Wait before asking again')
  await expect(again).toBeEnabled()

  // An accepted code whose result says it worked leaves the prompt alone.
  s.submit = (route) => json(route, { seq: 5 })
  await code.fill('111111')
  await verify.click()
  s.status = { state: 'needs_2fa', two_fa_prompt: 2, two_fa_result_seq: 5, two_fa_result_ok: true }
  await tick(page)
  await expect(modal(page)).toContainText('Code submitted — waiting for confirmation…')

  s.status = 'drop'
  await tick(page)
  await expect(modal(page)).toBeVisible()
  s.status = { state: 'connected' }
  await tick(page)
  await expect(modal(page)).toHaveCount(0)
  await expect(page.getByText('Signed in to Blink')).toBeVisible()
})

test('an error that was dismissed stays dismissed until it changes', async ({ page }) => {
  const s = await openApp(page, { state: 'error' })
  const banner = page.locator('.auth-error-banner.show')
  await expect(banner).toContainText('Blink authentication failed.')
  await banner.getByRole('button', { name: 'Dismiss' }).click()
  await expect(banner).toHaveCount(0)
  await tick(page)
  await expect(banner).toHaveCount(0)

  s.status = { state: 'error', message: 'Blink refused the password' }
  await tick(page)
  await expect(banner).toContainText('Blink refused the password')

  s.status = {}
  await tick(page)
  await expect(banner).toHaveCount(0)
})

test('a request refused because the sign-in ran out goes to the sign-in page', async ({ page }) => {
  // 204 leaves the page where it is, so what ran on it can still be counted.
  let asked = 0
  await page.route('**/login**', (route) => {
    asked += 1
    return route.fulfill({ status: 204, body: '' })
  })
  await page.route('**/api/ai/usage', (route) => json(route, { login_required: true }, 401))
  await page.route('**/api/ai/budget', (route) => json(route, { error: 'no' }, 401))
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="usage"]').click()
  await expect.poll(() => asked).toBeGreaterThan(0)
})
