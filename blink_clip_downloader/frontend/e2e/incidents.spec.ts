import type { Page } from '@playwright/test'

import { appApiUrl, test, expect } from './coverage-fixtures'

const SETTINGS = '/api/settings/incidents'

async function openIncidents(page: Page) {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="security"]').click()
  await page.locator('#page-security').getByRole('button', { name: 'Incidents' }).click()
  await expect(page.locator('[data-testid="incidents"]')).toBeVisible()
}

test.describe('Settings: one alert per incident', () => {
  test.afterEach(async ({ page }) => {
    // Put back over HTTP: a navigation here would throw away the test's coverage.
    await page.request.put(appApiUrl(SETTINGS), { data: {} })
  })

  test('saves how clips are grouped, and can turn grouping off', async ({ page }) => {
    await page.goto('/?tab=library')
    await page.locator('[data-tab="settings"]').click()
    const card = page.locator('[data-testid="incident-settings"]')
    const save = card.getByRole('button', { name: 'Save' })
    await expect(save).toBeDisabled()

    await card.getByLabel('Minutes between clips').fill('5')
    await card.getByLabel('Longest incident (minutes)').fill('45')
    await card.getByRole('switch', { name: 'One alert per incident' }).click()
    await save.click()

    await expect(page.getByText('Incident settings saved')).toBeVisible()
    await expect(save).toBeDisabled()
    const view = await (await page.request.get(appApiUrl(SETTINGS))).json()
    expect(view.settings).toEqual({ enabled: false, gap_minutes: 5, max_minutes: 45 })
  })
})

test.describe('Security Events: incidents', () => {
  test('shows what the server groups from the library', async ({ page }) => {
    const answer = page.waitForResponse((response) => response.url().includes('/api/security/incidents'))
    await openIncidents(page)

    const { incidents } = await (await answer).json()
    // Nothing is seeded as suspicious, but other specs analyze clips.
    if (incidents.length) await expect(page.locator('.incident').first()).toBeVisible()
    else await expect(page.getByText('No incidents yet')).toBeVisible()
    await expect(page.locator('[data-testid="security-timeline"]')).toHaveCount(0)
  })

  test("plays an incident's clips in order across cameras", async ({ page }) => {
    // Grouping needs clips flagged as suspicious, which nothing seeded is (an
    // analysis row would move other specs' counts), so the list is answered
    // here. The clips it names are real ones.
    const clips = [
      ['e2e-clip-003', 'Front Door', '2026-12-20T12:00:00+00:00', 'Someone at the door'],
      ['e2e-clip-004', 'Backyard', '2026-12-20T12:01:00+00:00', 'Someone by the car'],
      ['e2e-clip-005', 'Garage', '2026-12-20T12:02:00+00:00', 'Someone at the garage'],
    ].map(([clip_id, camera, timestamp, summary]) => ({
      clip_id,
      camera,
      timestamp,
      summary,
      duration: 10,
      severity: 'suspicious',
      risk_score: 60,
    }))
    await page.route('**/api/security/incidents*', (route) =>
      route.fulfill({
        json: {
          incidents: [
            {
              id: 'e2e-clip-003',
              started_at: clips[0].timestamp,
              ended_at: clips[2].timestamp,
              cameras: ['Front Door', 'Backyard', 'Garage'],
              severity: 'suspicious',
              risk_score: 60,
              clips,
            },
          ],
          total: 1,
          truncated: false,
        },
      }),
    )
    await openIncidents(page)
    const incident = page.locator('.incident')
    await expect(incident).toContainText('3 clips from Front Door, Backyard, Garage')

    await incident.getByRole('button', { name: 'Play in order' }).click()

    const modal = page.locator('.modal-bg.open')
    const title = modal.locator('.modal-title')
    await expect(title).toContainText('Front Door')
    await expect(modal.getByRole('checkbox', { name: 'Auto-play next clip' })).toBeChecked()
    await modal.getByTitle('Next (↓)').click()
    await expect(title).toContainText('Backyard')
    await modal.getByTitle('Next (↓)').click()
    await expect(title).toContainText('Garage')
    // The incident ends here, whatever else the Library holds.
    await modal.getByTitle('Next (↓)').click()
    await expect(title).toContainText('Garage')
  })
})
