import type { Page, Route } from '@playwright/test'
import { test, expect } from './coverage-fixtures'

// biometrics-detection-settings.spec.ts saves real settings on a healthy
// server. This scripts the window on installs that are not: analysis or face
// recognition off, no object detection, settings changed away from the add-on
// configuration, and loads and saves that fail or arrive late. The Recognition
// results panel's less common wordings are here too.

const SETTINGS_URL = '**/api/ai/detection-settings'

const DEFAULTS = {
  face_bypass_enabled: true,
  strict_stranger_check: true,
  min_face_sightings: 1,
  ignore_unclear_faces: false,
  name_people_in_summaries: true,
  routine_door_use: false,
  alert_min_confidence: 0.6,
  risk_alert_threshold: 0,
}

function answer(over: Record<string, unknown> = {}, settings: Record<string, unknown> = {}) {
  return {
    settings: { ...DEFAULTS, ...settings },
    defaults: DEFAULTS,
    changed: [],
    max_face_sightings: 3,
    face_recognition_enabled: true,
    analysis_enabled: true,
    object_detection_enabled: true,
    routine_door_blockers: [],
    ...over,
  }
}

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

async function openBiometrics(page: Page) {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="biometrics"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="biometrics"]')
}

const cog = (page: Page) => page.locator('.biometrics-page button[aria-label="Detection settings"]')
const dialogOf = (page: Page) => page.getByRole('dialog', { name: 'Detection settings' })

test('settings that cannot be loaded offer another try', async ({ page }) => {
  let failing = true
  await page.route(SETTINGS_URL, (route) =>
    failing ? route.fulfill({ status: 500, body: '' }) : json(route, answer({ analysis_enabled: false })),
  )
  await openBiometrics(page)
  await cog(page).click()
  const dialog = dialogOf(page)
  await expect(dialog).toContainText("Couldn't load the settings.")
  await expect(dialog.getByRole('button', { name: 'Use defaults' })).toHaveCount(0)

  failing = false
  await dialog.getByRole('button', { name: 'Try again' }).click()
  await expect(dialog).toContainText("AI analysis isn't configured, so these have no effect yet.")
  await expect(dialog.getByRole('button', { name: 'Use defaults' })).toBeDisabled()
})

test('every setting changed from the add-on configuration says so and can be put back', async ({ page }) => {
  await page.route(SETTINGS_URL, (route) =>
    json(
      route,
      answer(
        {
          face_recognition_enabled: false,
          object_detection_enabled: false,
          routine_door_blockers: ['Enhanced Detection'],
          defaults: { ...DEFAULTS, risk_alert_threshold: 80 },
        },
        { ignore_unclear_faces: true, routine_door_use: true, alert_min_confidence: 0.755, risk_alert_threshold: 0 },
      ),
    ),
  )
  await openBiometrics(page)
  await cog(page).click()
  const dialog = dialogOf(page)
  await expect(dialog).toContainText("Face recognition is off in the add-on's Configuration tab")
  await expect(dialog).toContainText('Enhanced Detection is off')
  await expect(dialog).toContainText("Needs Enhanced Detection in the add-on's Configuration tab.")
  await expect(dialog).toContainText('Changed from the add-on configuration (off)')
  await expect(dialog).toContainText('Changed from the add-on configuration (60%)')
  await expect(dialog).toContainText('Changed from the add-on configuration (80)')

  const source = dialog.locator('.setting-source')
  await expect(source).toHaveCount(4)
  for (let left = 4; left > 0; left -= 1) {
    await source.first().getByRole('button', { name: 'Use that instead' }).click()
    await expect(source).toHaveCount(left - 1)
  }
})

test('an add-on setting that is on or off is named that way', async ({ page }) => {
  await page.route(SETTINGS_URL, (route) =>
    json(
      route,
      answer(
        { defaults: { ...DEFAULTS, ignore_unclear_faces: true } },
        { ignore_unclear_faces: false, risk_alert_threshold: 30 },
      ),
    ),
  )
  await openBiometrics(page)
  await cog(page).click()
  const dialog = dialogOf(page)
  await expect(dialog).toContainText('Changed from the add-on configuration (on)')
  await expect(dialog).toContainText('Changed from the add-on configuration (off)')
})

test('emptied number boxes keep the last value, and a refused save says why', async ({ page }) => {
  const saved: unknown[] = []
  await page.route(SETTINGS_URL, (route) => {
    if (route.request().method() !== 'PUT') return json(route, answer())
    saved.push(route.request().postDataJSON())
    return json(route, { error: 'The disk is full.' }, 507)
  })
  await openBiometrics(page)
  await cog(page).click()
  const dialog = dialogOf(page)
  const confidence = dialog.getByRole('spinbutton', { name: 'Send an alert when the AI is at least this sure' })
  const risk = dialog.getByRole('spinbutton', { name: 'Flag a clip anyway at this security score' })
  for (const box of [confidence, risk]) {
    await box.fill('')
    await box.press('Tab')
  }
  await expect(dialog.getByRole('button', { name: 'Save' })).toBeDisabled()

  await confidence.fill('75')
  await confidence.press('Tab')
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('Failed to save: The disk is full.')).toBeVisible()
  expect(saved).toEqual([{ alert_min_confidence: 0.75 }])
  await expect(dialog).toBeVisible()
})

test('an answer for a window that was closed and reopened is ignored', async ({ page }) => {
  const held: Route[] = []
  await page.route(SETTINGS_URL, (route) => {
    held.push(route)
  })
  await openBiometrics(page)
  const dialog = dialogOf(page)
  for (let i = 0; i < 2; i += 1) {
    await cog(page).click()
    await expect.poll(() => held.length).toBe(i + 1)
    await dialog.getByRole('button', { name: 'Cancel' }).click()
    await expect(dialog).toHaveCount(0)
  }
  await cog(page).click()
  await expect.poll(() => held.length).toBe(3)

  await json(held[2], answer({ analysis_enabled: false }))
  await expect(dialog).toContainText("AI analysis isn't configured")
  // The two earlier answers land late: one with other settings, one a failure.
  await json(held[0], answer({ face_recognition_enabled: false }))
  await held[1].fulfill({ status: 500, body: '' })
  await page.waitForTimeout(300)
  await expect(dialog).toContainText("AI analysis isn't configured")
  await expect(dialog).not.toContainText("Couldn't load the settings.")
})

const STATS = '**/api/ai/faces/recognition-stats'

function stats(over: Record<string, unknown> = {}) {
  return {
    days: 30,
    recognition_enabled: true,
    ignore_unclear_faces: false,
    clips_checked: 4,
    clips_with_faces: 1,
    clips_recognized: 0,
    clips_set_aside: 0,
    faces_seen: 1,
    faces_matched: 1,
    faces_unclear: 0,
    held_back: {
      unfamiliar: 1,
      too_small: 0,
      unclear_ignorable: 0,
      unclear: 0,
      not_approved: 0,
      extra_people: 0,
      unexamined: 0,
    },
    ...over,
  }
}

async function refresh(page: Page) {
  await page.locator('.app-nav-action-row button[title="Refresh"]').click()
}

test('the recognition figures word one face, all matched or all unclear, and survive a failed reload', async ({
  page,
}) => {
  let current: unknown = stats()
  await page.route(STATS, (route) =>
    current === null ? route.fulfill({ status: 500, body: '' }) : json(route, current),
  )
  await openBiometrics(page)
  const panel = page.locator('.recognition-results-card')
  await expect(panel.locator('.faces-line')).toHaveText('1 face seen, all matched a household member.')
  await expect(panel).toContainText("Why 1 clip didn't count")

  current = stats({ faces_seen: 3, faces_matched: 1, faces_unclear: 2 })
  await refresh(page)
  await expect(panel.locator('.faces-line')).toContainText('2 matched nobody, all of them unclear.')

  current = stats({ faces_seen: 3, faces_matched: 1, faces_unclear: 0 })
  await refresh(page)
  await expect(panel.locator('.faces-line')).toHaveText('3 faces seen: 1 matched a household member, 2 matched nobody.')

  current = stats({ clips_with_faces: 0 })
  await refresh(page)
  await expect(panel).toContainText(/no faces/i)

  current = null
  await refresh(page)
  await expect(panel).toContainText(/no faces/i)
})

test('a slow recognition answer does not replace a newer one', async ({ page }) => {
  const held: Route[] = []
  await page.route(STATS, (route) => {
    held.push(route)
  })
  await openBiometrics(page)
  await expect.poll(() => held.length).toBe(1)
  await refresh(page)
  await expect.poll(() => held.length).toBe(2)
  await json(held[1], stats())
  const panel = page.locator('.recognition-results-card')
  await expect(panel.locator('.faces-line')).toContainText('1 face seen')
  await json(held[0], stats({ faces_seen: 9, faces_matched: 9 }))
  await page.waitForTimeout(300)
  await expect(panel.locator('.faces-line')).toContainText('1 face seen')
})

test('a slow or failed list of people does not replace a newer one', async ({ page }) => {
  const held: Route[] = []
  let holding = false
  await page.route(/\/api\/ai\/faces(\?.*)?$/, (route) => {
    if (route.request().method() !== 'GET' || !holding) return route.fallback()
    held.push(route)
  })
  await openBiometrics(page)
  await expect(page.locator('.biometrics-page')).toContainText('Everything here stays local.')
  holding = true
  for (let i = 1; i <= 3; i += 1) {
    await refresh(page)
    await expect.poll(() => held.length).toBe(i)
  }
  const list = {
    available: false,
    recognition_enabled: true,
    analysis_enabled: true,
    frame_width: 640,
    faces: [],
    models: null,
  }
  await json(held[2], list)
  const gone = page.getByText('Face-recognition dependencies are not available')
  await expect(gone).toBeVisible()
  await held[0].fulfill({ status: 500, body: '' })
  await json(held[1], { ...list, available: true })
  await page.waitForTimeout(300)
  await expect(gone).toBeVisible()
})
