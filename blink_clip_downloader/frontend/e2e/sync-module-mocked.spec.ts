import type { Page, Route } from '@playwright/test'
import { appPathname, test, expect } from './coverage-fixtures'

// sync-module.spec.ts arms a healthy system and sync-module-failures.spec.ts
// covers one that cannot be listed. This scripts an arm or disarm that fails,
// and answers that arrive after newer ones.

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

function gate() {
  let open = () => {}
  const wait = new Promise<void>((resolve) => {
    open = resolve
  })
  return { wait, open: () => open() }
}

function syncModule(name: string, armed: boolean | null, over: Record<string, unknown> = {}) {
  return {
    name,
    network_id: name === 'Home' ? 1 : 2,
    serial: `${name}-serial`,
    version: '2.13.30',
    status: 'online',
    online: true,
    armed,
    region_id: 'e2e',
    local_storage: false,
    cameras: [
      {
        id: name === 'Home' ? 11 : 21,
        name: `${name} camera`,
        armed: true,
        online: true,
        battery_state: 'ok',
        battery_level: null,
        wifi_strength: null,
        type: 'catalina',
      },
    ],
    ...over,
  }
}

interface Script {
  modules: unknown[]
  armFails: boolean
  held: ReturnType<typeof gate> | null
  asked: number
}

async function open(page: Page, modules: unknown[]) {
  const s: Script = { modules, armFails: false, held: null, asked: 0 }
  await page.route('**/api/auth/status', (route) => json(route, { state: 'connected' }))
  await page.route('**/api/sync-modules/schedules', (route) => json(route, { schedules: [], timezone: 'UTC' }))
  await page.route('**/api/sync-modules', async (route) => {
    s.asked += 1
    const answer = s.modules
    const held = s.held
    s.held = null
    if (held) await held.wait
    return answer.length === 1 && answer[0] === 'fail' ? route.fulfill({ status: 500, body: '' }) : json(route, answer)
  })
  await page.route(
    (url) => /^\/api\/sync-modules\/.+\/arm$/.test(appPathname(url.toString())),
    (route) => (s.armFails ? route.fulfill({ status: 502, body: '' }) : json(route, { ok: true })),
  )
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="syncmodule"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="syncmodule"]')
  return s
}

const tab = (page: Page) => page.locator('.syncmodule-page')
const refresh = (page: Page) => page.locator('.app-nav-action-row button[title="Refresh"]')
const card = (page: Page, name: string) => page.locator('.sync-module-card', { hasText: `${name}-serial` })

test('an arm or disarm that the add-on refuses is reported by name', async ({ page }) => {
  const s = await open(page, [syncModule('Home', true), syncModule('Cabin', true)])
  s.armFails = true

  await tab(page).getByRole('button', { name: 'Disarm Entire System' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Could not disarm: Home, Cabin')).toBeVisible()

  s.modules = [syncModule('Home', false), syncModule('Cabin', false)]
  await refresh(page).click()
  await expect(tab(page).getByRole('button', { name: 'Arm Entire System' })).toBeVisible()
  await tab(page).getByRole('button', { name: 'Arm Entire System' }).click()
  await expect(page.getByText('Could not arm: Home, Cabin')).toBeVisible()

  await card(page, 'Home').getByRole('switch').first().click()
  await expect(page.getByText('Failed to arm Home', { exact: true })).toBeVisible()
  await card(page, 'Home').getByRole('switch').nth(1).click()
  await expect(page.getByText(/Failed to (arm|disarm) Home camera/)).toBeVisible()
})

test('turning off the last armed module asks first, and can be declined', async ({ page }) => {
  const s = await open(page, [syncModule('Home', true)])
  await card(page, 'Home').getByRole('switch').first().click()
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  await expect(card(page, 'Home').locator('.p-tag', { hasText: 'Armed' }).first()).toBeVisible()

  // Leaving the tab and coming back draws the switch from the module again.
  await page.locator('.app-nav-tab[data-tab="status"]').click()
  await page.locator('.app-nav-tab[data-tab="syncmodule"]').click()
  s.armFails = true
  await card(page, 'Home').getByRole('switch').first().click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Failed to disarm Home', { exact: true })).toBeVisible()
  await card(page, 'Home').getByRole('switch').nth(1).click()
  await expect(page.getByText('Failed to disarm Home camera')).toBeVisible()
})

test('a camera that left the list while it was being armed is only reported', async ({ page }) => {
  const s = await open(page, [syncModule('Home', true)])
  const slow = gate()
  await page.route(
    (url) => appPathname(url.toString()).startsWith('/api/sync-modules/cameras/'),
    async (route) => {
      await slow.wait
      return json(route, { ok: true })
    },
  )
  await card(page, 'Home').getByRole('switch').nth(1).click()
  s.modules = [syncModule('Home', true, { cameras: [] })]
  await refresh(page).click()
  await expect(card(page, 'Home').getByRole('switch')).toHaveCount(1)
  slow.open()
  await expect(page.getByText('Home camera disarmed')).toBeVisible()
})

test('a first load that answers after a refresh has is dropped, whether it worked or failed', async ({ page }) => {
  for (const first of [[syncModule('Old', true)], ['fail']]) {
    const slow = gate()
    let asked = 0
    await page.unrouteAll({ behavior: 'ignoreErrors' })
    await page.route('**/api/auth/status', (route) => json(route, { state: 'connected' }))
    await page.route('**/api/sync-modules/schedules', (route) => json(route, { schedules: [], timezone: 'UTC' }))
    await page.route('**/api/sync-modules', async (route) => {
      asked += 1
      if (asked > 1) return json(route, [syncModule('Home', true)])
      await slow.wait
      return first[0] === 'fail' ? route.fulfill({ status: 500, body: '' }) : json(route, first)
    })
    await page.goto('/?tab=library')
    await page.locator('.app-nav-tab[data-tab="status"]').click()
    await page.locator('.app-nav-tab[data-tab="syncmodule"]').click()
    await expect.poll(() => asked).toBe(1)
    const landed = page.waitForResponse('**/api/sync-modules')
    await refresh(page).click()
    await landed
    await expect(card(page, 'Home')).toBeVisible()
    const late = page.waitForResponse('**/api/sync-modules')
    slow.open()
    await late
    await expect(card(page, 'Home')).toBeVisible()
    await expect(tab(page).getByText('Failed to load sync modules.')).toHaveCount(0)
  }
})

test('a refresh, or a list of USB clips, that is overtaken is dropped', async ({ page }) => {
  const s = await open(page, [syncModule('Home', true, { local_storage: true })])
  await expect(card(page, 'Home')).toBeVisible()

  const slowList = gate()
  s.held = slowList
  s.modules = [syncModule('Old', true)]
  const before = s.asked
  await refresh(page).click()
  await expect.poll(() => s.asked).toBe(before + 1)
  s.modules = [syncModule('Home', true, { local_storage: true })]

  const slowClips = gate()
  let clipsAsked = 0
  await page.route('**/api/clips?*source=local_storage*', async (route) => {
    clipsAsked += 1
    if (clipsAsked > 1) return json(route, [])
    await slowClips.wait
    return json(route, [])
  })
  await refresh(page).click()
  await expect.poll(() => clipsAsked).toBe(1)
  await refresh(page).click()
  await expect.poll(() => clipsAsked).toBe(2)
  const lateList = page.waitForResponse('**/api/sync-modules')
  slowList.open()
  await lateList
  slowClips.open()
  await expect(card(page, 'Home')).toBeVisible()
  await expect(card(page, 'Old')).toHaveCount(0)
})
