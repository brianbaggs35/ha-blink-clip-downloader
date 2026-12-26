import { appApiUrl, test, expect } from './coverage-fixtures'

const AUTH_ENDPOINT = '/api/auth/2fa'

test.beforeEach(async ({ page }) => {
  // Any six-digit code other than the simulated valid/error codes puts the
  // standalone server into its needs_2fa state without adding a test-only
  // control endpoint.
  await page.request.post(appApiUrl(AUTH_ENDPOINT), { data: { code: '000000' } })
})

test.afterEach(async ({ page }) => {
  // Leave the shared backend connected for the next spec file.
  await page.request.post(appApiUrl(AUTH_ENDPOINT), { data: { code: '123456' } })
})

test('shows 2FA, rejects a wrong code, then accepts a valid code @standalone', async ({ page }) => {
  await page.goto('/')

  const modal = page.locator('.modal-bg.open', { hasText: 'Two-Factor Authentication' })
  await expect(modal).toBeVisible()

  await modal.locator('#two-fa-code').fill('12')
  await modal.getByRole('button', { name: 'Verify' }).click()
  await expect(modal).toContainText('Please enter exactly 6 digits.')

  await modal.locator('#two-fa-code').fill('111111')
  await modal.getByRole('button', { name: 'Verify' }).click()
  await expect(modal).toContainText('Incorrect verification code. Please try again.', {
    timeout: 5000,
  })

  await modal.locator('#two-fa-code').fill('123456')
  await modal.getByRole('button', { name: 'Verify' }).click()
  await expect(modal).toBeHidden({ timeout: 5000 })
  await expect(page.getByText('Signed in to Blink')).toBeVisible()
})

test('asks again with a usable form after an earlier code was accepted @standalone', async ({ page }) => {
  await page.goto('/')
  const modal = page.locator('.modal-bg.open', { hasText: 'Two-Factor Authentication' })
  await modal.locator('#two-fa-code').fill('123456')
  await modal.getByRole('button', { name: 'Verify' }).click()
  await expect(modal).toBeHidden({ timeout: 5000 })

  // Blink asks for a code again while the page stays open.
  await page.request.post(appApiUrl(AUTH_ENDPOINT), { data: { code: '000000' } })

  await expect(modal).toBeVisible({ timeout: 5000 })
  await expect(modal.getByRole('button', { name: 'Verify' })).toBeEnabled()
})

test('sends a new code on request and keeps the prompt open @standalone', async ({ page }) => {
  await page.goto('/')
  const modal = page.locator('.modal-bg.open', { hasText: 'Two-Factor Authentication' })
  await modal.locator('#two-fa-code').fill('111111')
  await modal.getByRole('button', { name: 'Send a new code' }).click()

  await expect(modal).toContainText('Blink has sent a new code.', { timeout: 5000 })
  await expect(modal.locator('#two-fa-code')).toHaveValue('')
  await expect(modal.getByRole('button', { name: 'Verify' })).toBeEnabled()
  await expect(modal.getByRole('button', { name: 'Send a new code' })).toBeEnabled()
})

test('shows and dismisses an authentication error banner @standalone', async ({ page }) => {
  // The fake server reserves 999999 for a deterministic full-auth failure.
  await page.request.post(appApiUrl(AUTH_ENDPOINT), { data: { code: '999999' } })
  await page.goto('/')

  const banner = page.locator('.auth-error-banner.show')
  await expect(banner).toContainText('Blink authentication failed (simulated E2E error).')
  await banner.getByRole('button', { name: 'Dismiss' }).click()
  await expect(page.locator('.auth-error-banner.show')).toHaveCount(0)
})

test('the authentication error banner fits inside a phone-width window and can be dismissed @standalone', async ({
  page,
}) => {
  await page.request.post(appApiUrl(AUTH_ENDPOINT), { data: { code: '999999' } })
  await page.setViewportSize({ width: 375, height: 700 })
  await page.goto('/')

  const banner = page.locator('.auth-error-banner.show')
  await expect(banner).toContainText('Blink authentication failed (simulated E2E error).')
  // The whole banner is on screen, not pushed past the right edge...
  const box = (await banner.boundingBox())!
  expect(box.x).toBeGreaterThanOrEqual(0)
  expect(box.x + box.width).toBeLessThanOrEqual(375)
  // ...so its Dismiss button can be reached.
  await banner.getByRole('button', { name: 'Dismiss' }).click({ timeout: 5000 })
  await expect(page.locator('.auth-error-banner.show')).toHaveCount(0)
})

test('the authentication error banner stays centred over the content area on a wide window @standalone', async ({
  page,
}) => {
  await page.request.post(appApiUrl(AUTH_ENDPOINT), { data: { code: '999999' } })
  await page.setViewportSize({ width: 1280, height: 800 })
  await page.goto('/')

  const banner = page.locator('.auth-error-banner.show')
  await expect(banner).toContainText('Blink authentication failed (simulated E2E error).')
  const box = (await banner.boundingBox())!
  // The content area is the window minus the 264px sidebar.
  expect(box.x + box.width / 2).toBeCloseTo(264 + (1280 - 264) / 2, 0)
  expect(box.width).toBeLessThanOrEqual(480)
})
