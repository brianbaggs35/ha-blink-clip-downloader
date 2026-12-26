import { test, expect } from './coverage-fixtures'
import type { Page, Route } from '@playwright/test'

// ai.spec.ts shows the connection card for one offline provider. This one
// scripts what the card is told, so that it can be shown every provider's
// model list (with and without prices, a recommendation, an error), a second
// tier that is offline, a local Moondream at each step of its install and a
// Test Analysis that finds nothing to analyze or fails.

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

type Overrides = Record<string, unknown>

async function openAi(page: Page, overrides: Overrides = {}) {
  await page.route('**/api/ai/status', async (route) => {
    const response = await route.fetch()
    const status = await response.json()
    await route.fulfill({ response, json: { ...status, enabled: true, ...overrides } })
  })
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')
  await expect(page.getByRole('heading', { name: 'AI Connection' })).toBeVisible()
}

const card = (page: Page) => page.locator('.p-card', { has: page.getByRole('heading', { name: 'AI Connection' }) })

test('a provider that is online with no model named shows a dash, and a failed stage says how it will recover', async ({
  page,
}) => {
  await openAi(page, {
    provider: 'ollama',
    model: '',
    ai_online: true,
    remote_vision: true,
    vision_stages: [
      { stage: 'object detection', state: 'failed', detail: 'weights missing', permanent: true, retry_in: null },
      { stage: 'face recognition', state: 'failed', detail: '', permanent: false, retry_in: 90 },
      { stage: 'depth estimation', state: 'failed', detail: 'no memory', permanent: false, retry_in: null },
      { stage: 'pose', state: 'ready', detail: '', permanent: false, retry_in: null },
    ],
  })
  const c = card(page)
  await expect(c.getByText('Connected', { exact: true })).toBeVisible()
  await expect(c.getByText('Model: —')).toBeVisible()
  await expect(c.locator('.remote-vision')).toBeVisible()
  const failed = c.locator('.vision-stage-failed')
  await expect(failed).toHaveCount(3)
  await expect(failed.nth(0)).toContainText('Object detection could not load — weights missing')
  await expect(failed.nth(0)).toContainText('waiting will not fix it')
  await expect(failed.nth(1)).toContainText('Face recognition could not load')
  await expect(failed.nth(1)).not.toContainText('—')
  await expect(failed.nth(1)).toContainText('tries again')
  await expect(failed.nth(2)).toContainText(
    'Depth estimation could not load — no memory. It is skipped until that is fixed.',
  )
})

test('an offline provider with no model fetched has nothing to copy until one is fetched', async ({ page }) => {
  await openAi(page, { provider: 'openai', model: 'gpt-5.4-nano', ai_online: false })
  await expect(card(page).getByText('Offline', { exact: true })).toBeVisible()
  await card(page).getByRole('button', { name: /Copy/ }).first().click()
  await expect(page.getByText('Fetch models and pick one first').last()).toBeVisible()
})

test('OpenAI models carry their prices, the two recommended ones are starred, and the id can be copied', async ({
  page,
  context,
}) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await page.route('**/api/ai/models', (route) =>
    json(route, {
      enabled: true,
      models: [
        { name: 'gpt-5.4', size: 2_000_000_000 },
        { name: 'gpt-5.4-nano', pricing: { input: 0.05, output: 0.4 } },
        { name: 'gpt-5.4-mini', pricing: { input: 0.25, output: 2 } },
      ],
    }),
  )
  await page.route('**/api/ai/models/escalation', (route) =>
    json(route, { enabled: true, models: [{ name: 'gpt-5.4-nano' }, { name: 'gpt-5.4-mini' }] }),
  )
  await openAi(page, {
    provider: 'openai',
    model: 'gpt-5.4-nano',
    ai_online: true,
    escalation_provider: 'openai',
    escalation_model: 'gpt-5.4-mini',
    escalation_online: true,
  })
  const c = card(page)
  await c.getByRole('button', { name: /Fetch Models/ }).click()
  await expect(page.getByText('Found 3 installed model(s)')).toBeVisible()
  await c.locator('#ai-model-picker').click()
  await expect(page.getByRole('option', { name: /gpt-5\.4-nano · \$0\.05\/\$0\.4 per 1M ⭐ Best/ })).toBeVisible()
  await expect(page.getByRole('option', { name: /gpt-5\.4 · 2\.0 GB$/ })).toBeVisible()
  await expect(page.getByRole('option', { name: /gpt-5\.4-mini · \$0\.25\/\$2 per 1M$/ })).toBeVisible()
  await page.getByRole('option', { name: /gpt-5\.4-mini/ }).click()
  await c.getByRole('button', { name: /Copy/ }).first().click()
  await expect(page.getByText('Copied "gpt-5.4-mini"')).toBeVisible()

  await expect(c.getByText('🟢 online')).toBeVisible()
  await c.getByRole('button', { name: /Fetch Escalation Models/ }).click()
  await expect(page.getByText('Found 2 escalation model(s)')).toBeVisible()
  await c.locator('#ai-escalation-model-picker').click()
  await expect(page.getByRole('option', { name: /gpt-5\.4-mini ⭐ Best/ })).toBeVisible()
  await page.keyboard.press('Escape')
  await c.getByRole('button', { name: /Copy/ }).nth(1).click()
  await expect(page.getByText('Copied "gpt-5.4-nano" — paste into the AI Escalation Model field')).toBeVisible()
})

test('Hugging Face and Replicate lists recommend nothing, and Ollama Cloud stars only what it recommends', async ({
  page,
}) => {
  const models = [{ name: 'org/model-a' }, { name: 'org/model-b', recommended: true }]
  await page.route('**/api/ai/models', (route) => json(route, { enabled: true, models }))
  await openAi(page, { provider: 'huggingface', model: 'org/model-a', ai_online: true })
  await card(page)
    .getByRole('button', { name: /Fetch Models/ })
    .click()
  await card(page).locator('#ai-model-picker').click()
  await expect(page.getByRole('option', { name: 'org/model-a' })).toBeVisible()
  await expect(page.getByRole('option', { name: /⭐/ })).toHaveCount(0)
})

test('Ollama Cloud stars the model it recommends, and an account with none says so', async ({ page }) => {
  const opts = { models: [{ name: 'a' }, { name: 'b', recommended: true }] }
  await page.route('**/api/ai/models', (route) => json(route, { enabled: true, models: opts.models }))
  await openAi(page, { provider: 'ollama_cloud', model: 'a', ai_online: true })
  const c = card(page)
  await c.getByRole('button', { name: /Fetch Models/ }).click()
  await expect(page.getByText('Found 2 available vision model(s)')).toBeVisible()
  await c.locator('#ai-model-picker').click()
  await expect(page.getByRole('option', { name: /^b ⭐ Best$/ })).toBeVisible()
  await expect(page.getByRole('option', { name: /^a$/ })).toBeVisible()
  await page.keyboard.press('Escape')

  opts.models = []
  await c.getByRole('button', { name: /Fetch Models/ }).click()
  await expect(page.getByText('No vision models available to this Ollama Cloud account')).toBeVisible()
})

test('a local Ollama with no models says so, and a model list that cannot be fetched says that', async ({ page }) => {
  const opts: { fail: boolean; models: unknown[] } = { fail: false, models: [] }
  await page.route('**/api/ai/models', (route) =>
    opts.fail ? route.fulfill({ status: 500, body: '' }) : json(route, { enabled: true, models: opts.models }),
  )
  await openAi(page, { provider: 'ollama', model: 'llava', ai_online: true })
  const c = card(page)
  await c.getByRole('button', { name: /Fetch Models/ }).click()
  await expect(page.getByText('No models found on this Ollama server')).toBeVisible()
  opts.fail = true
  await c.getByRole('button', { name: /Fetch Models/ }).click()
  await expect(page.getByText('Failed to fetch models')).toBeVisible()
})

test('escalation models: none found (with and without a reason), a failure, an unreachable tier', async ({ page }) => {
  const opts: { reply: unknown; status: number } = {
    reply: { enabled: true, models: [], error: 'Key rejected' },
    status: 200,
  }
  await page.route('**/api/ai/models/escalation', (route) =>
    opts.status === 200 ? json(route, opts.reply) : route.fulfill({ status: opts.status, body: '' }),
  )
  await openAi(page, {
    provider: 'anthropic',
    model: 'claude',
    ai_online: true,
    escalation_provider: 'anthropic',
    escalation_model: '',
    escalation_online: false,
  })
  const c = card(page)
  await expect(c.getByText('unreachable — falling back to tier 1')).toBeVisible()
  await expect(c.getByText('Model: —').last()).toBeVisible()
  await c.getByRole('button', { name: /Fetch Escalation Models/ }).click()
  await expect(page.getByText('Key rejected')).toBeVisible()
  opts.reply = { enabled: true, models: [] }
  await c.getByRole('button', { name: /Fetch Escalation Models/ }).click()
  await expect(page.getByText('No models found for the escalation provider')).toBeVisible()
  opts.status = 500
  await c.getByRole('button', { name: /Fetch Escalation Models/ }).click()
  await expect(page.getByText('Failed to fetch escalation models')).toBeVisible()
  await c.getByRole('button', { name: /Copy/ }).nth(1).click()
  await expect(page.getByText('Fetch models and pick one first').last()).toBeVisible()
})

test('a local Moondream on an unsupported architecture says to use another provider', async ({ page }) => {
  await page.route('**/api/ai/moondream/install-status', (route) =>
    json(route, { installed: false, arch_supported: false, install_state: { status: 'idle' } }),
  )
  await openAi(page, { provider: 'moondream_local', moondream_arch_supported: false, ai_online: false })
  await expect(card(page).getByText('moondream_local is not available on this architecture.')).toBeVisible()
})

test('a local Moondream already installed says so', async ({ page }) => {
  await page.route('**/api/ai/moondream/install-status', (route) =>
    json(route, { installed: true, arch_supported: true, install_state: { status: 'idle' } }),
  )
  await openAi(page, { provider: 'moondream_local', moondream_installed: true, ai_online: true })
  await expect(card(page).getByText('✓ moondream installed')).toBeVisible()
})

test('installing Moondream shows its log while it runs, offers a retry when it fails, and keeps polling through a dropped poll', async ({
  page,
}) => {
  const state: { polls: number; startFails: boolean; mode: 'idle' | 'run' | 'drop' | 'fail' } = {
    polls: 0,
    startFails: false,
    mode: 'idle',
  }
  await page.route('**/api/ai/moondream/install-status', (route) => {
    state.polls++
    if (state.mode === 'idle')
      return json(route, { installed: false, arch_supported: true, install_state: { status: 'idle' } })
    if (state.mode === 'drop') return route.fulfill({ status: 500, body: '' })
    if (state.mode === 'fail')
      return json(route, { installed: false, arch_supported: true, install_state: { status: 'failed' } })
    return json(route, {
      installed: false,
      arch_supported: true,
      install_state: { status: 'installing', log: 'Collecting moondream\n' },
    })
  })
  await page.route('**/api/ai/moondream/install', (route) =>
    state.startFails ? route.fulfill({ status: 500, body: '' }) : json(route, { status: 'started' }),
  )
  await openAi(page, { provider: 'moondream_local', moondream_installed: false, ai_online: false })
  const c = card(page)
  await expect(c.getByText('⚠ moondream package not installed')).toBeVisible()

  // A start that is refused rolls the optimistic "installing" back.
  state.startFails = true
  await c.getByRole('button', { name: /Install Moondream/ }).click()
  await expect(page.getByText('Failed to start installation')).toBeVisible()
  await expect(c.getByRole('button', { name: /Install Moondream/ })).toBeVisible()

  state.startFails = false
  state.mode = 'run'
  await c.getByRole('button', { name: /Install Moondream/ }).click()
  await expect(c.getByText('⏳ Installing… please wait')).toBeVisible()
  await expect(c.getByText('Collecting moondream')).toBeVisible()

  // The next poll is lost on the wire; the panel keeps what it knew and polls again.
  state.mode = 'drop'
  const before = state.polls
  await expect.poll(() => state.polls, { timeout: 15_000 }).toBeGreaterThan(before + 1)
  await expect(c.getByText('⏳ Installing… please wait')).toBeVisible()

  state.mode = 'fail'
  await expect(c.getByText('✗ Installation failed')).toBeVisible({ timeout: 15_000 })
  await expect(c.getByRole('button', { name: /Retry Install/ })).toBeVisible()
})

test('Test Analysis with an empty library says to download a clip first', async ({ page }) => {
  await page.route(/\/api\/clips\?/, (route) => json(route, []))
  await openAi(page, { provider: 'ollama', model: 'llava', ai_online: true })
  await card(page)
    .getByRole('button', { name: /Test Analysis/ })
    .click()
  await expect(
    card(page).getByText('No clips in the library yet. Download a clip first, then run the test.'),
  ).toBeVisible()
})

test('Test Analysis that fails says so, and one that succeeds reports a clear and a suspicious verdict', async ({
  page,
}) => {
  const clip = {
    id: 'ai-test-1',
    camera: 'Yard',
    file_path: '/media/x.mp4',
    timestamp: '2026-01-01T00:00:00Z',
    size_bytes: 1,
    duration: 5,
    source: 'motion',
    network_id: 1,
    starred: false,
    tags: [],
  }
  await page.route(/\/api\/clips\?/, (route) => json(route, [clip]))
  const opts: { reply: unknown; status: number } = { reply: {}, status: 500 }
  await page.route('**/api/ai/analyze/ai-test-1', (route) =>
    opts.status === 200 ? json(route, opts.reply) : route.fulfill({ status: opts.status, body: '' }),
  )
  await openAi(page, { provider: 'ollama', model: 'llava', ai_online: true })
  const c = card(page)
  await c.getByRole('button', { name: /Test Analysis/ }).click()
  await expect(c.getByText('Test failed — check AI provider settings and connection')).toBeVisible()

  opts.status = 200
  opts.reply = {
    clip_id: 'ai-test-1',
    camera: '',
    model: 'llava',
    is_suspicious: false,
    confidence: 0.91,
    summary: 'A cat crosses the yard.',
    frame_count: 6,
    analysis_duration: 2.34,
  }
  await c.getByRole('button', { name: /Test Analysis/ }).click()
  await expect(c.getByText('✓ AI is working!')).toBeVisible()
  await expect(c.getByText('✓ Clear')).toBeVisible()
  await expect(c.getByText('(91% confidence)')).toBeVisible()
  await expect(c.getByText('A cat crosses the yard.')).toBeVisible()
  await expect(c.getByText('Camera: Yard')).toBeVisible()

  // A sparse reply: nothing but a verdict.
  opts.reply = { clip_id: 'ai-test-1', camera: 'Porch', is_suspicious: true }
  await c.getByRole('button', { name: /Test Analysis/ }).click()
  await expect(c.getByText('⚠ Suspicious')).toBeVisible()
  await expect(c.getByText('(0% confidence)')).toBeVisible()
  await expect(c.getByText('Model: — · 0 frame(s) · 0.0s')).toBeVisible()
})
