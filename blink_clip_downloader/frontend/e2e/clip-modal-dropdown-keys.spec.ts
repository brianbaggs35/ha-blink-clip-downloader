import type { Page } from '@playwright/test'
import { test, expect } from './coverage-fixtures'
import { makeClip, serveClips } from './media-fixtures'

// The face-report picker in the clip modal's AI panel is a real PrimeVue Select:
// a role="combobox" that keeps focus while its list is open. The modal's own keys
// (arrows move between clips, F/M/L fullscreen/mute/loop, Escape closes) must not
// run on top of the keys the dropdown uses. Two enrolled people are served and the
// clip is real VP9 media, so what the keys do to the player can be read back.

const CLIP = 'e2e-clip-004'
const RESULT = {
  clip_id: CLIP,
  camera: 'Front Door',
  model: 'llava',
  is_suspicious: false,
  confidence: 0.7,
  summary: 'Someone walked past.',
  frame_count: 3,
  analyzed_at: '2026-01-05T10:00:00Z',
  response_text: '{}',
}

let clip: Buffer | undefined

async function openPicker(page: Page) {
  await page.route('**/api/auth/status', (route) => route.fulfill({ json: { state: 'connected' } }))
  await page.route(`**/api/ai/results/${CLIP}`, (route) => route.fulfill({ json: RESULT }))
  await page.route('**/api/ai/faces', (route) =>
    route.fulfill({ json: { faces: [{ name: 'Frank' }, { name: 'Mia' }, { name: 'Lee' }], enabled: true } }),
  )
  await serveClips(page, (clip ??= makeClip(8)))
  await page.goto('/?tab=library')
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
  await page.locator(`.clip-card[data-id="${CLIP}"]`).click()
  const modal = page.locator('.modal-bg.open')
  await expect(modal.locator('.modal-title')).toContainText('—')
  await modal.locator('.ai-panel-hdr').click()
  await modal.getByRole('button', { name: 'Report a missed face match' }).click()
  const picker = modal.locator('#clip-ai-face-report-name')
  await expect(picker).toBeVisible()
  // The wrapper is not focusable; the combobox inside it is.
  await picker.getByRole('combobox').focus()
  return { modal, picker, title: await modal.locator('.modal-title').innerText() }
}

test('the arrow keys move through the dropdown instead of switching clips', async ({ page }) => {
  const { modal, picker, title } = await openPicker(page)
  await page.keyboard.press('ArrowDown')
  await expect(page.getByRole('listbox')).toBeVisible()
  // The list opens on "Not sure / someone else"; two more presses reach the second person.
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('listbox')).toHaveCount(0)
  await expect(picker).toContainText('Mia')
  // Still the clip the report is about, and still open.
  await expect(modal.locator('.modal-title')).toHaveText(title)
})

test('typing a name to find it does not mute, loop or fullscreen the clip', async ({ page }) => {
  const { modal, picker, title } = await openPicker(page)
  const video = modal.locator('video')
  const state = () =>
    video.evaluate((el: HTMLVideoElement) => ({
      muted: el.muted,
      loop: el.loop,
      full: document.fullscreenElement !== null,
    }))
  const before = await state()

  // M, then L: the first letters of "Mia" and "Lee", which are also the modal's mute and loop keys.
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('m')
  await page.keyboard.press('Enter')
  await expect(picker).toContainText('Mia')
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('l')
  await page.keyboard.press('Enter')
  await expect(picker).toContainText('Lee')
  expect(await state()).toEqual(before)
  await expect(modal.locator('.modal-title')).toHaveText(title)
  await expect(page.locator('.toast')).toHaveCount(0)
})

test('Escape closes the open list first and the clip modal only on the next press', async ({ page }) => {
  const { modal } = await openPicker(page)
  await page.keyboard.press('ArrowDown')
  await expect(page.getByRole('listbox')).toBeVisible()

  await page.keyboard.press('Escape')
  await expect(page.getByRole('listbox')).toHaveCount(0)
  await expect(modal).toBeVisible()

  await page.keyboard.press('Escape')
  await expect(modal).toHaveCount(0)
})

test('Space on the closed dropdown opens it and leaves playback alone', async ({ page }) => {
  const { modal } = await openPicker(page)
  const video = modal.locator('video')
  await expect.poll(() => video.evaluate((el: HTMLVideoElement) => !el.paused && el.currentTime > 0.3)).toBe(true)
  await page.keyboard.press(' ')
  await expect(page.getByRole('listbox')).toBeVisible()
  expect(await video.evaluate((el: HTMLVideoElement) => el.paused)).toBe(false)
})
