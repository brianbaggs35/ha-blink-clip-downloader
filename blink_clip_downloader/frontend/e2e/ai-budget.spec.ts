import { test, expect } from './coverage-fixtures'
import type { Page } from '@playwright/test'

// The e2e backend's AI is a local one, so the first test checks what that
// shows and that the budget endpoint really stores what it is given. A paid
// provider's card, the paused banners and the confirmation are driven by
// answering the endpoint here.

const PAID = {
  enabled: true,
  monthly_usd: 10,
  at_limit: 'warn',
  month: '2026-12',
  month_name: 'December',
  resets_on: '2027-01-01',
  spent_usd: 8.1,
  level: 'warning',
  paused: false,
  escalation_paused: false,
  waiting: 0,
  paid: true,
  can_budget: true,
  unpriced_models: [],
}

async function answerBudget(page: Page, budget: Record<string, unknown>) {
  const saved: unknown[] = []
  let current = budget
  await page.route('**/api/ai/budget', (route) => {
    if (route.request().method() === 'PUT') {
      const settings = route.request().postDataJSON() as Record<string, unknown>
      saved.push(settings)
      current = { ...current, ...settings }
    }
    return route.fulfill({ contentType: 'application/json', body: JSON.stringify(current) })
  })
  return saved
}

async function openTab(page: Page, tab: string) {
  await page.goto('./?tab=library')
  await page.locator(`.app-nav-tab[data-tab="${tab}"]`).click()
  await page.waitForSelector(`.app-nav-tab.active[data-tab="${tab}"]`)
}

test('a local provider has nothing to budget, and a saved budget is kept', async ({ page }) => {
  await openTab(page, 'usage')
  await expect(page.getByTestId('budget-free')).toBeVisible()

  const before = await (await page.request.get('./api/ai/budget')).json()
  const saved = await page.request.put('./api/ai/budget', { data: { monthly_usd: 12.5, at_limit: 'pause' } })
  expect(saved.ok()).toBe(true)
  const after = await (await page.request.get('./api/ai/budget')).json()
  expect(after).toMatchObject({ monthly_usd: 12.5, at_limit: 'pause', paused: false })

  await page.request.put('./api/ai/budget', {
    data: { monthly_usd: before.monthly_usd, at_limit: before.at_limit },
  })
})

test('the card shows what is used and saves a new budget', async ({ page }) => {
  const saved = await answerBudget(page, PAID)
  await openTab(page, 'usage')
  const card = page.getByTestId('budget-card')
  await expect(card.getByTestId('budget-spent')).toHaveText('December: $8.10 of $10.00')
  await expect(card.getByText('81%')).toBeVisible()

  await card.getByLabel('Budget per month in US dollars (0 is off)').fill('25')
  await card.locator('.p-select').click()
  await page.getByRole('option', { name: 'Pause automatic analysis' }).click()
  await card.getByRole('button', { name: 'Save Budget' }).click()

  await expect(card.getByTestId('budget-spent')).toHaveText('December: $8.10 of $25.00')
  expect(saved).toEqual([{ monthly_usd: 25, at_limit: 'pause' }])
})

test('a used-up budget is shown on the AI and Status tabs and asked about before analyzing', async ({ page }) => {
  await answerBudget(page, { ...PAID, at_limit: 'pause', spent_usd: 11, level: 'limit', paused: true, waiting: 3 })
  let analyzed = 0
  await page.route('**/api/ai/analyze/*', (route) => {
    analyzed += 1
    return route.fulfill({ status: 500, body: '' })
  })

  await openTab(page, 'status')
  await expect(page.getByTestId('budget-banner')).toContainText('Automatic AI analysis is paused.')

  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await expect(page.getByTestId('budget-banner')).toContainText('3 clip(s) are waiting')

  await page.getByRole('button', { name: 'Test Analysis' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog).toContainText('AI budget used up')
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(dialog).toHaveCount(0)
  expect(analyzed).toBe(0)
})
