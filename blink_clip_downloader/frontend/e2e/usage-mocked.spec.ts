import { test, expect } from './coverage-fixtures'
import type { Page, Route } from '@playwright/test'

// ai-usage-breakdown.spec.ts and usage-sparse.spec.ts drive the tab with a
// paid provider and with a local one. This scripts the rest of what the
// endpoints can say: a note for every provider, a bucket key the page does not
// recognise, a rollup that cannot be fetched, the assistant's own spend, and
// Clear Stats declined, refused and done while a week is on screen.

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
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
    by_model: [{ model: 'gpt-5.4-nano', analyses: 10, tokens_prompt: 1000, tokens_completion: 500, cost: 0.5 }],
    total_estimated_cost: 0.5,
    daily: [],
    ...over,
  }
}

interface Scripted {
  usage: Record<string, unknown>
  periods: Record<string, unknown> | 'fail'
  clear: 'ok' | 'fail'
  calls: string[]
}

async function openUsage(page: Page, initial: Partial<Scripted> = {}) {
  const state: Scripted = { usage: usage(), periods: { weekly: [], monthly: [] }, clear: 'ok', calls: [], ...initial }
  await page.route('**/api/ai/usage/periods', (route) =>
    state.periods === 'fail' ? route.fulfill({ status: 500, body: '' }) : json(route, state.periods),
  )
  await page.route('**/api/ai/usage', (route) => {
    if (route.request().method() === 'DELETE') {
      state.calls.push('DELETE')
      return state.clear === 'ok' ? json(route, { cleared: true }) : route.fulfill({ status: 500, body: '' })
    }
    return json(route, state.usage)
  })
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="usage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="usage"]')
  return state
}

const tab = (page: Page) => page.locator('#page-usage')
const granularity = (page: Page) => page.locator('#page-usage .usage-history-head').getByRole('button')

for (const [provider, words, showsEscalation] of [
  ['ollama_cloud', 'hosted Ollama service', false],
  ['moondream_local', 'runs entirely on-device', false],
  ['openai', 'OpenAI charges per token', false],
  ['replicate', 'Replicate bills its official language models', false],
  ['huggingface', 'Hugging Face Inference Providers charges per token', true],
  ['anthropic', 'Anthropic (Claude) charges per token', false],
  ['moondream_cloud', 'Moondream Cloud bills per API request', false],
  ['ollama', 'Ollama (Local/LAN) runs on your own hardware', false],
] as const) {
  test(`the ${provider} provider is explained in its own words`, async ({ page }) => {
    await openUsage(page, {
      usage: usage({
        provider,
        total_escalations: showsEscalation ? 2 : 0,
        total_escalation_tokens: showsEscalation ? 40 : 0,
      }),
    })
    await expect(tab(page).getByText(words)).toBeVisible()
    if (showsEscalation) await expect(tab(page).getByText('Two-tier escalation')).toBeVisible()
    else await expect(tab(page).getByText('Two-tier escalation')).toHaveCount(0)
  })
}

test('sparse rows are filled in, and the assistant has its own tiles when it has spent something', async ({ page }) => {
  await openUsage(page, {
    usage: usage({
      model: '',
      by_model: [
        { model: '', escalated: true },
        { model: 'gpt-5.4-nano', assistant: true, analyses: 3, cost: 0.1 },
      ],
      assistant: { questions: 3, tokens_prompt: 10, tokens_completion: 5, tokens_total: 15, cost: 0.1 },
      daily: [{ day: '', cost: null }],
    }),
  })
  await expect(tab(page).getByTestId('usage-assistant-questions')).toContainText('3')
  await expect(tab(page).getByTestId('usage-assistant-tokens')).toContainText('15')
  await expect(tab(page).getByTestId('usage-assistant-cost')).toBeVisible()
  await expect(tab(page).locator('.usage-table').first().locator('tbody tr').first()).toContainText('— (escalated)')
  await expect(tab(page).locator('.usage-table').first().locator('tbody tr').nth(1)).toContainText(
    '(assistant questions)',
  )
  await expect(tab(page).locator('.usage-history-table tbody tr').first()).toContainText('—')
})

test('assistant questions with no price recorded show no assistant cost', async ({ page }) => {
  await openUsage(page, {
    usage: usage({ assistant: { questions: 2, tokens_prompt: 1, tokens_completion: 1, tokens_total: 2, cost: null } }),
  })
  await expect(tab(page).getByTestId('usage-assistant-questions')).toBeVisible()
  await expect(tab(page).getByTestId('usage-assistant-cost')).toHaveCount(0)
})

test('week and month labels are made readable and a key nobody recognises is shown as it came', async ({ page }) => {
  await openUsage(page, {
    periods: {
      weekly: [
        { period: '2026-W07', analyses: 1, tokens_total: 10, cost: 0.01 },
        { period: 'sometime', analyses: 2, tokens_total: 20, cost: null },
        { period: '', analyses: 0, tokens_total: 0, cost: null },
      ],
      monthly: [
        { period: '2026-02', analyses: 1, tokens_total: 10, cost: 0.01 },
        { period: '2026-13', analyses: 1, tokens_total: 10, cost: null },
      ],
    },
  })
  await granularity(page).filter({ hasText: 'Week' }).click()
  const rows = tab(page).locator('.usage-history-table tbody tr')
  await expect(rows.nth(0)).toContainText('Week 07, 2026')
  await expect(rows.nth(1)).toContainText('sometime')
  await expect(rows.nth(2)).toContainText('—')
  await granularity(page).filter({ hasText: 'Month' }).click()
  await expect(rows.nth(0)).toContainText('February 2026')
  await expect(rows.nth(1)).toContainText('2026-13')
})

test('a rollup that cannot be fetched says so, and an empty one says there was no activity', async ({ page }) => {
  const state = await openUsage(page, { periods: 'fail' })
  await granularity(page).filter({ hasText: 'Week' }).click()
  await expect(tab(page).getByText('Could not load weekly usage.')).toBeVisible()
  await granularity(page).filter({ hasText: 'Month' }).click()
  await expect(tab(page).getByText('Could not load monthly usage.')).toBeVisible()
  state.periods = { weekly: [], monthly: [] }
  await granularity(page).filter({ hasText: 'Day' }).click()
  await expect(tab(page).getByText('No analysis activity in the last 14 days.')).toBeVisible()
})

test('Clear Stats can be declined, refused, and done while a week is on screen', async ({ page }) => {
  const state = await openUsage(page, {
    periods: { weekly: [{ period: '2026-W07', analyses: 1, tokens_total: 10, cost: 0.01 }], monthly: [] },
  })
  await granularity(page).filter({ hasText: 'Week' }).click()
  await expect(tab(page).locator('.usage-history-table tbody tr').first()).toContainText('Week 07, 2026')

  await tab(page)
    .getByRole('button', { name: /Clear Stats/ })
    .click()
  await page.getByRole('button', { name: 'Cancel', exact: true }).click()
  expect(state.calls).toEqual([])

  state.clear = 'fail'
  await tab(page)
    .getByRole('button', { name: /Clear Stats/ })
    .click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Failed to clear usage stats')).toBeVisible()

  state.clear = 'ok'
  state.usage = usage({ total_analyses: 0, total_tokens: 0, by_model: [], total_estimated_cost: null })
  state.periods = { weekly: [], monthly: [] }
  await tab(page)
    .getByRole('button', { name: /Clear Stats/ })
    .click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('AI usage stats cleared')).toBeVisible()
  await expect(tab(page).getByText('No analysis activity in the last 12 weeks.')).toBeVisible()
})
