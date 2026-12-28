import { appApiUrl, test, expect } from './coverage-fixtures'

// Notes on clips against the real backend and its real search index. Uses the
// "Test Scratch" clip seeded for starring, and takes its note off again over
// HTTP afterwards, so no other spec sees it.

const CLIP = 'e2e-scratch-star'
const NOTE_URL = `/api/clips/${CLIP}/note`

test.beforeEach(async ({ page }) => {
  await page.goto('/?tab=library')
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
})

test.afterEach(async ({ page }) => {
  await page.request.put(appApiUrl(NOTE_URL), { data: { note: '' } })
})

test('a saved note marks the clip and the search finds the clip by it', async ({ page }) => {
  const card = page.locator(`.clip-card[data-id="${CLIP}"]`)
  await expect(card).toBeVisible()
  await expect(card.locator('.note-badge')).toHaveCount(0)

  await card.click()
  const modal = page.locator('.modal-bg.open')
  const note = modal.getByLabel('Note')
  const save = modal.getByRole('button', { name: 'Save note' })
  await expect(save).toBeDisabled()
  await note.fill('Aardvark delivery, ask Sam')
  await save.click()
  await expect(save).toBeDisabled()
  await modal.locator('.modal-close').click()

  await expect(card.locator('.note-badge')).toHaveAttribute('title', 'Aardvark delivery, ask Sam')

  await page.locator('#search').fill('aardvark')
  await expect(page.locator('.clip-card')).toHaveCount(1)
  await expect(card.locator('.clip-snippet')).toContainText('Note:')
  await expect(card.locator('.clip-snippet mark')).toHaveText(['Aardvark'])
})

test('keys typed in a note stay in the note, and closing the player saves it', async ({ page }) => {
  const card = page.locator(`.clip-card[data-id="${CLIP}"]`)
  await card.click()
  const modal = page.locator('.modal-bg.open')
  const note = modal.getByLabel('Note')

  // "f" is the player's fullscreen key and the arrows change clip.
  await note.pressSequentially('left the gate off')
  await note.press('ArrowLeft')
  await note.press('Enter')
  await note.pressSequentially('f')
  await expect(note).toHaveValue('left the gate of\nff')
  await note.press('Escape')
  await expect(modal).toHaveCount(1)
  await modal.locator('.modal-close').click()

  await expect(card.locator('.note-badge')).toBeVisible()
  await card.click()
  await expect(note).toHaveValue('left the gate of\nff')

  await note.fill('')
  await note.press('Control+Enter')
  await modal.locator('.modal-close').click()
  await expect(card.locator('.note-badge')).toHaveCount(0)
})
