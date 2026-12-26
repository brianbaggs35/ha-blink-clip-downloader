import type { Page, Route } from '@playwright/test'
import { test, expect } from './coverage-fixtures'

// ai-budget.spec.ts sets a real budget. This scripts the card for what a test
// server cannot be: at the warning mark and at the limit, with a model that
// has no price, paused, on free hardware, and with saves that fail. It also
// covers the AI Usage tab's polling: answers that arrive after newer ones.

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

function budget(over: Record<string, unknown> = {}) {
  return {
    enabled: true,
    monthly_usd: 10,
    at_limit: 'warn',
    month: '2026-12',
    month_name: 'December',
    resets_on: '2027-01-01',
    spent_usd: 2,
    level: 'ok',
    paused: false,
    escalation_paused: false,
    waiting: 0,
    paid: true,
    can_budget: true,
    unpriced_models: [],
    ...over,
  }
}

function usage(over: Record<string, unknown> = {}) {
  return {
    enabled: true,
    provider: 'openai',
    model: 'gpt-5.4-nano',
    total_analyses: 10,
    total_tokens_prompt: 1000,
    total_tokens_completion: 500,
    total_tokens: 1500,
    total_escalations: 0,
    total_escalation_tokens: 0,
    by_model: [],
    total_estimated_cost: 0.5,
    daily: [],
    ...over,
  }
}

function gate() {
  let open = () => {}
  const wait = new Promise<void>((resolve) => {
    open = resolve
  })
  return { wait, open: () => open() }
}

async function openUsage(page: Page) {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="usage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="usage"]')
}

const card = (page: Page) => page.getByTestId('budget-card')

interface Script {
  budget: Record<string, unknown>
  save: { status: number; body: string } | null
  saved: unknown[]
}

async function scriptBudget(page: Page, initial: Record<string, unknown> = {}) {
  const s: Script = { budget: budget(initial), save: null, saved: [] }
  await page.route('**/api/ai/usage', (route) => json(route, usage()))
  await page.route('**/api/ai/budget', (route) => {
    if (route.request().method() !== 'PUT') return json(route, s.budget)
    if (s.save) return route.fulfill({ status: s.save.status, body: s.save.body })
    const body = route.request().postDataJSON() as Record<string, unknown>
    s.saved.push(body)
    s.budget = { ...s.budget, ...body }
    return json(route, s.budget)
  })
  return s
}

test('the budget card follows the spending as it nears and reaches the limit', async ({ page }) => {
  await page.clock.install()
  const s = await scriptBudget(page)
  await openUsage(page)
  await expect(card(page)).toContainText('December: $2.00 of $10.00')
  await expect(card(page)).toContainText('20%')

  s.budget = budget({
    spent_usd: 8.5,
    level: 'warning',
    unpriced_models: ['mystery-model'],
    escalation_paused: true,
  })
  await page.clock.runFor(10_000)
  await expect(card(page)).toContainText('85%')
  await expect(card(page)).toContainText('Spending on mystery-model is not counted')
  await expect(card(page)).toContainText('The second (escalation) model is paused until 2027-01-01')

  s.budget = budget({ spent_usd: 14, level: 'limit', paused: true, waiting: 3, at_limit: 'pause' })
  await page.clock.runFor(10_000)
  await expect(card(page)).toContainText('140%')
  await expect(card(page)).toContainText('Automatic analysis is paused until 2027-01-01')
  await expect(card(page)).toContainText('3 clip(s) are waiting.')

  s.budget = budget({ monthly_usd: 0, level: 'off' })
  await page.clock.runFor(10_000)
  await expect(card(page)).toContainText('December: $2.00 so far')
  await expect(card(page).locator('.p-progressbar')).toHaveCount(0)
})

test('a budget being edited is not overwritten, and an emptied one is saved as off', async ({ page }) => {
  await page.clock.install()
  const s = await scriptBudget(page)
  await openUsage(page)
  const amount = card(page).locator('#budget-amount')
  await expect(amount).toHaveValue('10')

  await amount.fill('')
  s.budget = budget({ monthly_usd: 99, spent_usd: 3 })
  await page.clock.runFor(10_000)
  await expect(card(page)).toContainText('December: $3.00 of $99.00')
  await expect(amount).toHaveValue('')

  await card(page).getByRole('button', { name: 'Save Budget' }).click()
  await expect(page.getByText('Budget saved')).toBeVisible()
  expect(s.saved).toEqual([{ monthly_usd: 0, at_limit: 'warn' }])
})

test('a budget that cannot be saved says why when the add-on does', async ({ page }) => {
  const s = await scriptBudget(page)
  await openUsage(page)
  s.save = { status: 500, body: '' }
  await card(page).getByRole('button', { name: 'Save Budget' }).click()
  await expect(page.getByText('Could not save the budget', { exact: true })).toBeVisible()

  s.save = { status: 400, body: JSON.stringify({ error: 'The amount is out of range' }) }
  await card(page).getByRole('button', { name: 'Save Budget' }).click()
  await expect(page.getByText('Could not save the budget: The amount is out of range')).toBeVisible()
})

for (const [name, over, words] of [
  ['free hardware', { paid: false }, 'it costs nothing per clip'],
  ['a model with no price', { can_budget: false, unpriced_models: ['a', 'b'] }, 'No price is known for a, b'],
] as const) {
  test(`the card explains itself for ${name}`, async ({ page }) => {
    await scriptBudget(page, over)
    await openUsage(page)
    await expect(card(page)).toContainText(words)
  })
}

test('usage and rollups that arrive after newer ones are dropped', async ({ page }) => {
  await page.clock.install()
  await page.route('**/api/ai/budget', (route) => json(route, budget({ enabled: false })))

  let usageAnswer = usage({ total_analyses: 111 })
  let usageGate: ReturnType<typeof gate> | null = null
  let usageAsked = 0
  await page.route('**/api/ai/usage', async (route) => {
    if (route.request().method() === 'DELETE') return json(route, { cleared: true })
    usageAsked += 1
    const answer = usageAnswer
    const held = usageGate
    usageGate = null
    if (held) await held.wait
    return json(route, answer)
  })
  const week = (analyses: number) => ({
    weekly: [{ period: '2026-W50', label: 'Week 50', analyses, tokens: 10, cost: 0.1 }],
    monthly: [],
  })
  let periodsGate: ReturnType<typeof gate> | null = null
  let periodsFail = false
  let periodsAsked = 0
  let analyses = 5
  await page.route('**/api/ai/usage/periods', async (route) => {
    periodsAsked += 1
    const fail = periodsFail
    const answer = week(analyses)
    const held = periodsGate
    periodsGate = null
    if (held) await held.wait
    return fail ? route.fulfill({ status: 500, body: '' }) : json(route, answer)
  })

  await openUsage(page)
  const tab = page.locator('#page-usage')
  const clips = tab.locator('.usage-stat', { hasText: 'Clips Analyzed' }).locator('.num')
  await expect(clips).toHaveText('111')
  await tab.locator('.usage-history-head').getByRole('button', { name: 'Week' }).click()
  await expect.poll(() => periodsAsked).toBe(1)

  // A poll that is still waiting when the next one answers changes nothing.
  for (const fail of [false, true]) {
    const usageHeld = gate()
    const periodsHeld = gate()
    usageGate = usageHeld
    usageAnswer = usage({ total_analyses: 222 })
    const usageBefore = usageAsked
    await page.clock.runFor(10_000)
    await expect.poll(() => usageAsked).toBeGreaterThanOrEqual(usageBefore + 1)

    usageAnswer = usage({ total_analyses: 333 })
    await page.clock.runFor(10_000)
    await expect(clips).toHaveText('333')
    usageHeld.open()

    periodsGate = periodsHeld
    periodsFail = fail
    analyses = 6
    const periodsBefore = periodsAsked
    await page.clock.runFor(10_000)
    await expect.poll(() => periodsAsked).toBeGreaterThanOrEqual(periodsBefore + 1)
    periodsFail = false
    analyses = 7
    await page.clock.runFor(10_000)
    await expect.poll(() => periodsAsked).toBeGreaterThanOrEqual(periodsBefore + 2)
    await expect(tab.locator('.usage-history-table tbody td').nth(1)).toHaveText('7')
    periodsHeld.open()
    await expect(tab.locator('.usage-history-table tbody td').nth(1)).toHaveText('7')
    await expect(clips).toHaveText('333')
  }
})

test('a usage page that cannot be fetched shows nothing, and unknown providers have their own words', async ({
  page,
}) => {
  await page.clock.install()
  await page.route('**/api/ai/budget', (route) => route.fulfill({ status: 500, body: '' }))
  let answer: Record<string, unknown> | null = null
  await page.route('**/api/ai/usage', (route) =>
    answer ? json(route, answer) : route.fulfill({ status: 500, body: '' }),
  )
  await openUsage(page)
  const tab = page.locator('#page-usage')
  await expect(tab.getByRole('heading', { name: 'AI Token Usage' })).toBeVisible()
  await expect(tab.locator('.usage-grid')).toHaveCount(0)

  answer = usage({ provider: '', model: '', total_tokens: 0, total_analyses: 2_500_000 })
  await page.clock.runFor(10_000)
  await expect(tab.locator('.usage-grid')).toContainText('2.50M')
  await expect(tab.locator('.status-row', { hasText: 'Provider' })).toContainText('—')

  answer = usage({ provider: 'brand-new-service' })
  await page.clock.runFor(10_000)
  await expect(tab.locator('.status-row', { hasText: 'Provider' })).toContainText('brand-new-service')
})
