import { test, expect } from './coverage-fixtures'

// A phone turned sideways, a very narrow phone, and a touch screen with no
// keyboard: the layouts that used to break there.
const TOUCH = { hasTouch: true, isMobile: true }

test.describe('phone turned sideways', () => {
  test.use({ viewport: { width: 844, height: 390 }, ...TOUCH })

  test('the Security Assistant keeps the conversation and the question box on screen', async ({ page }) => {
    await page.goto('./?tab=assistant')
    const input = page.getByTestId('assistant-input')
    await expect(input).toBeInViewport({ ratio: 1 })
    const conversation = await page.getByTestId('assistant-conversation').boundingBox()
    expect(conversation!.height).toBeGreaterThan(120)
    // The chat list moves into its drawer, leaving the width to the chat.
    await page.getByRole('button', { name: 'Chats' }).click()
    await expect(page.getByRole('button', { name: 'New chat' })).toBeVisible()
  })
})

test.describe('very narrow phone', () => {
  test.use({ viewport: { width: 320, height: 640 }, ...TOUCH })

  test('every Live View camera choice is on screen', async ({ page }) => {
    await page.goto('./?tab=liveview')
    const choices = page.locator('#page-liveview .camera-toggle button')
    await expect(choices.first()).toBeVisible()
    for (const choice of await choices.all()) {
      const box = await choice.boundingBox()
      expect(box!.x).toBeGreaterThanOrEqual(0)
      expect(box!.x + box!.width).toBeLessThanOrEqual(320)
    }
  })
})

test.describe('keyboard shortcut reminder', () => {
  test('is shown with a mouse', async ({ page }) => {
    await page.goto('./?tab=library')
    await page.locator('#page-library .clip-open').first().click()
    await expect(page.locator('.modal-bg.open .shortcut-hints')).toBeVisible()
  })

  test.describe('on a touch screen', () => {
    test.use({ viewport: { width: 390, height: 844 }, ...TOUCH })

    test('is left out', async ({ page }) => {
      await page.goto('./?tab=library')
      await page.locator('#page-library .clip-open').first().click()
      await expect(page.locator('.modal-bg.open')).toBeVisible()
      await expect(page.locator('.modal-bg.open .shortcut-hints')).toBeHidden()
    })
  })
})
