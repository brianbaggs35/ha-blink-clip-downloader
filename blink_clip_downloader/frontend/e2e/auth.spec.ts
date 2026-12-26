import type { Locator } from '@playwright/test'
import { appApiUrl, test, expect } from './coverage-fixtures'

const AUTH_ENDPOINT = '/api/auth/2fa'

const boxes = (modal: Locator) => modal.locator('.two-fa-box')

async function expectBoxes(modal: Locator, code: string) {
  await expect
    .poll(async () => boxes(modal).evaluateAll((els) => els.map((e) => (e as HTMLInputElement).value).join('')))
    .toBe(code)
}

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
  await page.goto('/?tab=library')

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
  await page.goto('/?tab=library')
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
  await page.goto('/?tab=library')
  const modal = page.locator('.modal-bg.open', { hasText: 'Two-Factor Authentication' })
  await modal.locator('#two-fa-code').fill('111111')
  await modal.getByRole('button', { name: 'Send a new code' }).click()

  await expect(modal).toContainText('Blink has sent a new code.', { timeout: 5000 })
  await expectBoxes(modal, '')
  await expect(modal.getByRole('button', { name: 'Verify' })).toBeEnabled()
  await expect(modal.getByRole('button', { name: 'Send a new code' })).toBeEnabled()
})

test('a typed code fills one box at a time and Enter sends it @standalone', async ({ page }) => {
  await page.goto('/?tab=library')
  const modal = page.locator('.modal-bg.open', { hasText: 'Two-Factor Authentication' })
  await expect(boxes(modal)).toHaveCount(6)
  await expect(boxes(modal).first()).toBeFocused()

  await page.keyboard.type('1234')
  await expectBoxes(modal, '1234')
  await expect(boxes(modal).nth(4)).toBeFocused()
  await page.keyboard.press('Backspace')
  await page.keyboard.press('Backspace')
  await expectBoxes(modal, '12')
  await expect(boxes(modal).nth(2)).toBeFocused()

  // A wrong last digit is one Backspace and the right one.
  await page.keyboard.type('3457')
  await page.keyboard.press('Backspace')
  await page.keyboard.type('6')
  await expectBoxes(modal, '123456')

  // A digit deleted from the middle can be typed back where it was.
  await boxes(modal).nth(2).click()
  await page.keyboard.press('Backspace')
  await expectBoxes(modal, '12456')
  await page.keyboard.type('3')
  await expectBoxes(modal, '123456')
  await expect(boxes(modal).nth(3)).toBeFocused()

  // And typing over a box that was tapped replaces its digit.
  await boxes(modal).nth(0).click()
  await page.keyboard.type('9')
  await expectBoxes(modal, '923456')
  await boxes(modal).nth(0).click()
  await page.keyboard.type('1')
  await expectBoxes(modal, '123456')
  await page.keyboard.press('Enter')
  await expect(modal).toBeHidden({ timeout: 5000 })
})

test('a pasted or suggested code fills all six boxes @standalone', async ({ page }) => {
  await page.goto('/?tab=library')
  const modal = page.locator('.modal-bg.open', { hasText: 'Two-Factor Authentication' })
  await expect(boxes(modal).first()).toBeFocused()

  // Pasted with a space, into a box in the middle.
  await boxes(modal)
    .nth(2)
    .evaluate((box) => {
      const data = new DataTransfer()
      data.setData('text/plain', ' 111 222 ')
      box.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
    })
  await expectBoxes(modal, '111222')

  // The way a keyboard's code suggestion arrives: all at once, with no key presses.
  await boxes(modal).nth(3).click()
  await page.keyboard.insertText('123456')
  await expectBoxes(modal, '123456')

  await modal.getByRole('button', { name: 'Verify' }).click()
  await expect(modal).toBeHidden({ timeout: 5000 })
})

test('the six code boxes fit on a narrow phone @standalone', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 })
  await page.goto('/?tab=library')
  const modal = page.locator('.modal-bg.open', { hasText: 'Two-Factor Authentication' })
  await expect(boxes(modal).first()).toBeVisible()

  const rects = await boxes(modal).evaluateAll((els) => els.map((e) => e.getBoundingClientRect().toJSON() as DOMRect))
  expect(new Set(rects.map((r) => r.y)).size).toBe(1)
  expect(rects[0]!.x).toBeGreaterThanOrEqual(0)
  expect(rects[5]!.x + rects[5]!.width).toBeLessThanOrEqual(320)
  for (const r of rects) expect(r.width).toBeGreaterThanOrEqual(28)
  await expect(boxes(modal).first()).toHaveCSS('text-align', 'center')
})

test('shows and dismisses an authentication error banner @standalone', async ({ page }) => {
  // The fake server reserves 999999 for a deterministic full-auth failure.
  await page.request.post(appApiUrl(AUTH_ENDPOINT), { data: { code: '999999' } })
  await page.goto('/?tab=library')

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
  await page.goto('/?tab=library')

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
  await page.goto('/?tab=library')

  const banner = page.locator('.auth-error-banner.show')
  await expect(banner).toContainText('Blink authentication failed (simulated E2E error).')
  const box = (await banner.boundingBox())!
  // The content area is the window minus the 264px sidebar.
  expect(box.x + box.width / 2).toBeCloseTo(264 + (1280 - 264) / 2, 0)
  expect(box.width).toBeLessThanOrEqual(480)
})
