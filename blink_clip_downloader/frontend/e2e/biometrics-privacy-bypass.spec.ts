import { appApiUrl, test, expect } from './coverage-fixtures'
import type { Page, Route } from '@playwright/test'

// Two things the Biometrics tab promises that no other spec reads back:
//
//  * the privacy banner, which is the only place a person is told that face
//    data stays on the device, that a backup is the one way it can leave, and
//    (while remote object detection is on) that the sampled frames are
//    uploaded to Hugging Face. The real server runs local detection, so the
//    remote wording comes from the real /api/ai/faces answer with
//    `remote_vision` switched on.
//  * the face-bypass activity card with something in it. Nothing seeded may
//    carry a bypass (biometrics-recognition-results.spec.ts and
//    library-filters.spec.ts count on that), so the two endpoints it reads
//    are answered here and the page around them stays real.
//
// Nothing here changes any data.

const FACES = /\/api\/ai\/faces(\?.*)?$/
const BYPASS_STATS = /\/api\/ai\/faces\/bypass-stats$/
const FEEDBACK = /\/api\/ai\/faces\/feedback$/

async function openBiometrics(page: Page) {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="biometrics"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="biometrics"]')
}

async function remoteVision(page: Page, on: boolean) {
  await page.route(FACES, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    const response = await route.fetch()
    await route.fulfill({ response, json: { ...(await response.json()), remote_vision: on } })
  })
}

async function answer(page: Page, url: RegExp, respond: (route: Route) => Promise<void>) {
  await page.route(url, respond)
}

const EVENT = (clip: string, names: string, camera: string, at: string) => ({
  clip_id: clip,
  camera,
  face_bypass_names: names,
  analyzed_at: at,
})

test.describe('privacy banner', () => {
  test('the real server runs local detection, so the banner has no upload exception', async ({ page }) => {
    const body = await (await page.request.get(appApiUrl('/api/ai/faces'))).json()
    expect(body.remote_vision).toBe(false)

    await openBiometrics(page)
    const banner = page.locator('.privacy-banner')
    await expect(banner).toContainText('Everything here stays local.')
    await expect(banner).toContainText('never sent to any AI provider')
    await expect(banner).toContainText('Backup & Restore tab')
    await expect(banner).toContainText('you choose whether enrolled faces go into it')
    await expect(banner).not.toContainText('One exception to know about')
    await expect(banner).not.toContainText('Hugging Face')
  })

  test('says so when object detection runs on Hugging Face and the frames are uploaded', async ({ page }) => {
    await remoteVision(page, true)
    await openBiometrics(page)
    const banner = page.locator('.privacy-banner')
    // Both promises stay on screen: the local one and its one exception.
    await expect(banner).toContainText('Everything here stays local.')
    await expect(banner).toContainText('One exception to know about')
    await expect(banner).toContainText('uploaded to it')
    await expect(banner).toContainText('which can show faces')
    await expect(banner).toContainText('Recognition itself, and everything enrolled here, still stays on this device.')
  })

  test('drops the exception again once detection is local', async ({ page }) => {
    await remoteVision(page, true)
    await openBiometrics(page)
    await expect(page.locator('.privacy-banner')).toContainText('One exception to know about')

    await page.unroute(FACES)
    await remoteVision(page, false)
    await page.getByRole('button', { name: 'Refresh', exact: true }).click()
    await expect(page.locator('.privacy-banner')).not.toContainText('One exception to know about')
  })
})

test.describe('face-bypass activity', () => {
  test('has nothing to report on the seeded data, and says when it will', async ({ page }) => {
    await openBiometrics(page)
    const card = page.locator('.bypass-activity-card')
    await expect(card).toContainText('No suspicious-flag bypass has fired yet')
    await expect(card.locator('.bypass-total')).toHaveCount(0)
  })

  test('lists the bypasses with who cleared them, on which camera', async ({ page }) => {
    await answer(page, BYPASS_STATS, (route) =>
      route.fulfill({
        json: {
          total_bypassed: 3,
          by_name: [
            { name: 'Alex E2E', count: 2 },
            { name: 'Jordan E2E', count: 1 },
          ],
          recent: [
            EVENT('c1', 'Alex E2E', 'Front Door', '2026-01-03T08:00:00Z'),
            EVENT('c2', 'Alex E2E, Jordan E2E', 'Driveway', '2026-01-02T08:00:00Z'),
            EVENT('c3', 'Jordan E2E', 'Backyard', '2026-01-01T08:00:00Z'),
          ],
        },
      }),
    )
    await openBiometrics(page)
    const card = page.locator('.bypass-activity-card')

    await expect(card.locator('.bypass-total')).toHaveText('3')
    await expect(card).toContainText('bypasses recorded')
    await expect(card.locator('.bypass-name-tags')).toContainText('Alex E2E × 2')
    await expect(card.locator('.bypass-name-tags')).toContainText('Jordan E2E × 1')

    const rows = card.locator('.bypass-recent-list').first().locator('li')
    await expect(rows).toHaveCount(3)
    await expect(rows.nth(0)).toContainText('Alex E2E')
    await expect(rows.nth(0)).toContainText('on Front Door')
    await expect(rows.nth(1)).toContainText('Alex E2E, Jordan E2E')
    await expect(rows.nth(1)).toContainText('on Driveway')
    await expect(rows.nth(2)).toContainText('on Backyard')
    // Only the empty-state sentence is gone, not the card.
    await expect(card).not.toContainText('No suspicious-flag bypass has fired yet')
  })

  test('reads "1 bypass recorded" for a single bypass', async ({ page }) => {
    await answer(page, BYPASS_STATS, (route) =>
      route.fulfill({
        json: {
          total_bypassed: 1,
          by_name: [{ name: 'Alex E2E', count: 1 }],
          recent: [EVENT('c1', 'Alex E2E', 'Front Door', '2026-01-03T08:00:00Z')],
        },
      }),
    )
    await openBiometrics(page)
    const card = page.locator('.bypass-activity-card')
    await expect(card.locator('.bypass-summary-row')).toHaveText(/^\s*1\s+bypass recorded\s*$/)
    await expect(card.locator('.bypass-summary-row')).not.toContainText('bypasses')
  })

  test('says so when the activity could not be loaded, and the rest of the tab still works', async ({ page }) => {
    await answer(page, BYPASS_STATS, (route) => route.fulfill({ status: 500, body: 'boom' }))
    await openBiometrics(page)
    await expect(page.locator('.bypass-activity-card')).toContainText('Failed to load bypass activity.')
    await expect(page.locator('.person-card').first()).toBeVisible()
  })

  test('still shows the bypasses when the accuracy reports cannot be loaded', async ({ page }) => {
    await answer(page, BYPASS_STATS, (route) =>
      route.fulfill({
        json: {
          total_bypassed: 1,
          by_name: [{ name: 'Alex E2E', count: 1 }],
          recent: [EVENT('c1', 'Alex E2E', 'Front Door', '2026-01-03T08:00:00Z')],
        },
      }),
    )
    await answer(page, FEEDBACK, (route) => route.fulfill({ status: 500, body: 'boom' }))
    await openBiometrics(page)
    const card = page.locator('.bypass-activity-card')
    await expect(card.locator('.bypass-total')).toHaveText('1')
    await expect(card).toContainText('No accuracy reports yet')
  })

  test('tells a wrong match from a missed one in the accuracy reports', async ({ page }) => {
    await answer(page, FEEDBACK, (route) =>
      route.fulfill({
        json: [
          {
            clip_id: 'c1',
            camera: 'Front Door',
            report_type: 'false_positive',
            note: 'that was the courier',
            person_name: 'Alex E2E',
            created_at: '2026-01-02T08:00:00Z',
          },
          {
            clip_id: 'c2',
            camera: 'Driveway',
            report_type: 'false_negative',
            note: '',
            person_name: '',
            created_at: '2026-01-01T08:00:00Z',
          },
        ],
      }),
    )
    await openBiometrics(page)
    const card = page.locator('.bypass-activity-card')
    const rows = card.locator('.bypass-feedback-section li')
    await expect(rows).toHaveCount(2)

    await expect(rows.nth(0)).toContainText('Wrong match')
    await expect(rows.nth(0)).toContainText('Alex E2E')
    await expect(rows.nth(0)).toContainText('on Front Door')
    await expect(rows.nth(0)).toContainText('"that was the courier"')
    // A wrong match has nothing to scan for; only a missed one offers the clip.
    await expect(rows.nth(0).getByRole('button', { name: 'Find faces in this clip' })).toHaveCount(0)

    await expect(rows.nth(1)).toContainText('Missed match')
    await expect(rows.nth(1)).toContainText('on Driveway')
    await expect(rows.nth(1).getByRole('button', { name: 'Find faces in this clip' })).toBeVisible()
  })
})
