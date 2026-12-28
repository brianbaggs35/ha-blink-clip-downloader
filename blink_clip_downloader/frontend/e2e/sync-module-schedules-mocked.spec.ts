import { test, expect } from './coverage-fixtures'
import type { Page, Route } from '@playwright/test'

// sync-module-schedules.spec.ts drives the real server, which only ever holds
// schedules this person just made: every one starts "Has not run yet", on the
// whole system, with a name and a preset day pattern. These tests script the
// schedules endpoint instead, to show what a card does with a list that has
// been running for a while -- outcomes of each kind, a sync module that has
// gone, a clock that reports nothing -- and with the failures that a real
// server only gives on a bad day.

interface Schedule {
  id: string
  name: string
  enabled: boolean
  action: 'arm' | 'disarm'
  time: string
  days: number[]
  scope: 'system' | 'sync_module'
  sync_module: string
  network_id: string
}

function schedule(id: string, overrides: Partial<Schedule> = {}): Schedule {
  return {
    id,
    name: '',
    enabled: true,
    action: 'arm',
    time: '22:00',
    days: [0, 1, 2, 3, 4, 5, 6],
    scope: 'system',
    sync_module: '',
    network_id: '',
    ...overrides,
  }
}

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

// The tab shows the schedules card only when there is a sync module, which the real add-on has only when Blink is
// connected. Registered first, so a test that scripts its own list of modules still takes priority.
test.beforeEach(async ({ page }) => {
  await page.route('**/api/sync-modules', (route) =>
    json(route, [
      {
        name: 'Hub One',
        network_id: 11,
        serial: null,
        version: null,
        status: 'online',
        online: true,
        armed: true,
        region_id: null,
        local_storage: false,
        cameras: [],
      },
    ]),
  )
})

async function openTab(page: Page) {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="syncmodule"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="syncmodule"]')
}

test('a list that has been running shows each kind of last outcome and a module that has gone', async ({ page }) => {
  const list = [
    schedule('a', { name: 'Night', days: [0, 2, 4] }),
    schedule('b', { action: 'disarm', time: '07:00', days: [5, 6] }),
    schedule('c', { scope: 'sync_module', sync_module: 'Old Garage', network_id: '9', enabled: false }),
    schedule('d', { days: [0, 1, 2, 3, 4] }),
  ]
  const outcomes = {
    a: { date: '2026-01-02', at: '2026-01-02T22:00:05Z', outcome: 'done', detail: 'Armed the system.' },
    b: { date: '2026-01-03', at: '2026-01-03T07:00:05Z', outcome: 'failed', detail: 'Blink did not answer.' },
    c: { date: '2026-01-04', at: '2026-01-04T22:00:05Z', outcome: 'missed', detail: 'The add-on was stopped.' },
  }
  // The add-on's clock reports a time but no zone.
  await page.route('**/api/sync-modules/schedules', (route) =>
    json(route, { schedules: list, outcomes, clock: { now: '21:00', timezone: '' } }),
  )
  await openTab(page)
  const card = page.getByTestId('arming-schedules')

  await expect(card).toContainText('it is 21:00 there now')
  await expect(card.locator('.as-row').nth(0)).toContainText('Mon, Wed, Fri')
  await expect(card.locator('.as-row').nth(0)).toContainText('Last ran 2026-01-02 22:00. Armed the system.')
  await expect(card.locator('.as-row').nth(1)).toContainText('Weekends')
  await expect(card.locator('.as-row').nth(1)).toContainText('Failed 2026-01-03 07:00. Blink did not answer.')
  await expect(card.locator('.as-row').nth(1).locator('.as-last')).toHaveClass(/as-last-bad/)
  await expect(card.locator('.as-row').nth(2)).toContainText('Missed 2026-01-04 22:00. The add-on was stopped.')
  await expect(card.locator('.as-row').nth(2)).toHaveClass(/as-off/)
  await expect(card.locator('.as-row').nth(3)).toContainText('Weekdays')
  await expect(card.locator('.as-row').nth(3)).toContainText('Has not run yet')

  // Editing the one saved for a module that no longer exists keeps it as a choice of its own.
  await card
    .locator('.as-row')
    .nth(2)
    .getByRole('button', { name: /^Edit / })
    .click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.locator('.p-select-label')).toContainText('Old Garage (not found)')
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(dialog).toHaveCount(0)
})

test('a clock that reports nothing leaves the intro without a time', async ({ page }) => {
  await page.route('**/api/sync-modules/schedules', (route) =>
    json(route, { schedules: [], outcomes: {}, clock: { now: '', timezone: '' } }),
  )
  await openTab(page)
  await expect(page.getByTestId('arming-schedules')).not.toContainText('there now')
})

test('a clock with a zone names it', async ({ page }) => {
  await page.route('**/api/sync-modules/schedules', (route) =>
    json(route, { schedules: [], outcomes: {}, clock: { now: '21:00', timezone: 'AST' } }),
  )
  await openTab(page)
  await expect(page.getByTestId('arming-schedules')).toContainText('it is 21:00 AST there now')
})

test('a list that will not load offers to try again', async ({ page }) => {
  let healthy = false
  await page.route('**/api/sync-modules/schedules', (route) =>
    healthy
      ? json(route, { schedules: [], outcomes: {}, clock: { now: '', timezone: '' } })
      : route.fulfill({ status: 500, body: 'no' }),
  )
  await openTab(page)
  const card = page.getByTestId('arming-schedules')
  await expect(card.getByText('Could not load the schedules.')).toBeVisible()
  await expect(card.getByRole('button', { name: 'Add schedule' })).toBeDisabled()

  healthy = true
  await card.getByRole('button', { name: 'Try again' }).click()
  await expect(card.getByText('No schedules yet')).toBeVisible()
})

test('a form missing its time or its days says what is left to do', async ({ page }) => {
  await page.route('**/api/sync-modules/schedules', (route) =>
    json(route, { schedules: [], outcomes: {}, clock: { now: '', timezone: '' } }),
  )
  await openTab(page)
  await page.getByRole('button', { name: 'Add schedule' }).click()
  const dialog = page.getByRole('dialog')

  await dialog.locator('input[type="time"]').fill('')
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(dialog.getByText('To save: set a time.')).toBeVisible()

  // Switch every day off, one at a time, and back on for one of them.
  for (const day of ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']) {
    await dialog.getByRole('button', { name: day, exact: true }).click()
  }
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(dialog.getByText('To save: set a time and pick at least one day.')).toBeVisible()

  await dialog.locator('input[type="time"]').fill('06:30')
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(dialog.getByText('To save: pick at least one day.')).toBeVisible()
})

test('a save the add-on refuses keeps the form open and says why', async ({ page }) => {
  await page.route('**/api/sync-modules/schedules', (route) => {
    if (route.request().method() === 'PUT') return json(route, { error: 'Too many schedules.' }, 400)
    return json(route, { schedules: [], outcomes: {}, clock: { now: '', timezone: '' } })
  })
  await openTab(page)
  await page.getByRole('button', { name: 'Add schedule' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('Too many schedules.')).toBeVisible()
  await expect(page.getByRole('dialog')).toBeVisible()
})

test('a switch or a delete the add-on refuses leaves the schedule as it was', async ({ page }) => {
  const list = [schedule('a', { name: 'Night' })]
  await page.route('**/api/sync-modules/schedules', (route) => {
    if (route.request().method() === 'PUT') return route.fulfill({ status: 500, body: '' })
    return json(route, { schedules: list, outcomes: {}, clock: { now: '', timezone: '' } })
  })
  await openTab(page)
  const row = page.getByTestId('arming-schedules').locator('.as-row')
  await row.locator('input[role="switch"]').click()
  await expect(page.getByText('Could not save the schedules.').last()).toBeVisible()
  await expect(row).not.toHaveClass(/as-off/)

  await row.getByRole('button', { name: /^Delete / }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Could not save the schedules.').last()).toBeVisible()
  await expect(row).toBeVisible()
})

test('declining a delete keeps the schedule', async ({ page }) => {
  const list = [schedule('a', { name: 'Night' })]
  let puts = 0
  await page.route('**/api/sync-modules/schedules', (route) => {
    if (route.request().method() === 'PUT') puts++
    return json(route, { schedules: list, outcomes: {}, clock: { now: '', timezone: '' } })
  })
  await openTab(page)
  await page.getByRole('button', { name: /^Delete / }).click()
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  expect(puts).toBe(0)
  await expect(page.locator('.as-row')).toHaveCount(1)
})

test('twenty schedules is the most, and Add is switched off', async ({ page }) => {
  const list = Array.from({ length: 20 }, (_, i) => schedule(`s${i}`, { name: `Night ${i}` }))
  await page.route('**/api/sync-modules/schedules', (route) =>
    json(route, { schedules: list, outcomes: {}, clock: { now: '', timezone: '' } }),
  )
  await openTab(page)
  await expect(page.getByRole('button', { name: 'Add schedule' })).toBeDisabled()
})

test('a schedule for one sync module saves against that module, and a sync-less module has no network id', async ({
  page,
}) => {
  let saved: Schedule[] = []
  await page.route('**/api/sync-modules', (route) =>
    json(route, [
      {
        name: 'Hub One',
        network_id: 11,
        serial: null,
        version: null,
        status: 'online',
        online: true,
        armed: true,
        region_id: null,
        local_storage: false,
        cameras: [],
      },
      {
        name: 'Mini',
        network_id: null,
        serial: null,
        version: null,
        status: 'online',
        online: true,
        armed: false,
        region_id: null,
        local_storage: false,
        cameras: [],
      },
    ]),
  )
  await page.route('**/api/sync-modules/schedules', (route) => {
    if (route.request().method() === 'PUT') {
      saved = (route.request().postDataJSON() as { schedules: Schedule[] }).schedules
      return json(route, { schedules: saved, outcomes: {}, clock: { now: '', timezone: '' } })
    }
    return json(route, { schedules: saved, outcomes: {}, clock: { now: '', timezone: '' } })
  })
  await openTab(page)
  for (const [module, networkId] of [
    ['Hub One', '11'],
    ['Mini', ''],
  ]) {
    await page.getByRole('button', { name: 'Add schedule' }).click()
    const dialog = page.getByRole('dialog')
    await dialog.locator('.p-select').click()
    await page.getByRole('option', { name: module }).click()
    await dialog.getByRole('button', { name: 'Save' }).click()
    await expect(page.getByText('Schedule saved').last()).toBeVisible()
    expect(saved.at(-1)).toMatchObject({ scope: 'sync_module', sync_module: module, network_id: networkId })
    await expect(dialog).toHaveCount(0)
  }
})
