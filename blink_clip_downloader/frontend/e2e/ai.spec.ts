import { test, expect } from './coverage-fixtures'

async function mockAiProvider(page: import('@playwright/test').Page, provider: string) {
  await page.route('**/api/ai/status', async (route) => {
    if (route.request().method() !== 'GET') {
      await route.fallback()
      return
    }
    const response = await route.fetch()
    const status = (await response.json()) as Record<string, unknown>
    await route.fulfill({ response, json: { ...status, provider } })
  })
}

// AI and AI Usage are both gated server-side on `analyzer is not None`
// (media_server/ai.py's _handle_ai_status/_handle_ai_usage) -- standalone_server.py
// wires in a real ClipAnalyzer pointed at an unreachable port specifically
// so these two tabs have something real to render (Offline, not "not
// configured"), without needing an actual Ollama/cloud provider.

test('AI tab shows the configured (offline) provider and lets you edit per-camera configs', async ({ page }) => {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')

  await expect(page.getByText('AI Connection')).toBeVisible()
  await expect(page.getByText('Offline')).toBeVisible()
  await expect(page.getByText('Provider:')).toContainText('Ollama (Local/LAN)')

  await expect(page.getByText('Camera Configurations')).toBeVisible()
  const description = 'e2e test: points at the driveway'
  // Each camera's fields live behind a collapsed accordion panel now —
  // expand Garage's before it's fillable.
  await page.locator('.p-accordionheader', { hasText: 'Garage' }).click()
  await page.locator('#cam-desc-Garage').fill(description)
  await page.getByRole('button', { name: '💾 Save Camera Configs' }).click()
  await expect(page.getByText('Camera configs saved')).toBeVisible()

  await page.reload()
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.locator('.p-accordionheader', { hasText: 'Garage' }).click()
  await expect(page.locator('#cam-desc-Garage')).toHaveValue(description)
})

test('a half-typed camera description survives a background refresh from another tab', async ({ page }) => {
  // The cross-tab refresh signal reloads this section from the server. It
  // has to skip that while the form is dirty, or an edit someone is still
  // typing is silently replaced by what is on disk. Deliberately leaves
  // nothing saved.
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')
  await page.locator('.p-accordionheader', { hasText: 'Backyard' }).click()

  const typed = 'e2e unsaved draft, never saved'
  await page.locator('#cam-desc-Backyard').fill(typed)
  await page.getByRole('button', { name: 'Refresh', exact: true }).click()

  await expect(page.locator('#cam-desc-Backyard')).toHaveValue(typed)
})

test('the Failed queue count opens a modal listing why each clip failed to analyze', async ({ page }) => {
  // standalone_server.py seeds one real failed analysis_queue row (on
  // e2e-failed-upload/Test Scratch), so /api/ai/queue/failed -- the
  // endpoint the modal itself calls -- returns real data from a real
  // query, no mocking needed. But the queue *count* AiStatusCards reads to
  // decide whether the button is even clickable only ever comes from a
  // real AnalysisQueue object (media_server/ai.py's _handle_ai_status), which
  // standalone_server.py deliberately never constructs (no queue-
  // processing loop runs against the unreachable analyzer -- see its own
  // module docstring) -- so status.queue.failed is always 0 from the real
  // endpoint. Mocking just that one field on top of the real response,
  // same approach as "the escalation tier shows..." below, makes the
  // button clickable without faking the part this test actually cares
  // about proving (the modal's real content).
  await page.route('**/api/ai/status', async (route) => {
    const response = await route.fetch()
    const status = (await response.json()) as Record<string, unknown>
    const queue = (status.queue as Record<string, unknown>) ?? {}
    await route.fulfill({ response, json: { ...status, queue: { ...queue, failed: 1 } } })
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')

  const failedButton = page.locator('.failed-stat-btn')
  await expect(failedButton).toBeEnabled()
  await failedButton.click()

  const dialog = page.getByRole('dialog', { name: 'Failed Analyses' })
  await expect(dialog).toBeVisible()
  await expect(dialog.locator('.failure-camera').first()).toHaveText('Test Scratch')
  await expect(dialog).toContainText('Simulated failure for e2e testing')

  await dialog.getByRole('button', { name: 'Close' }).click()
  await expect(dialog).not.toBeVisible()
})

const FULL_FAILURE = "Simulated failure for e2e testing\nProvider reported: model 'e2e-model' not found (HTTP 404)"

async function openFailedAnalyses(page: import('@playwright/test').Page) {
  // See the test above for why the queue count is mocked on top of the real response.
  await page.route('**/api/ai/status', async (route) => {
    const response = await route.fetch()
    const status = (await response.json()) as Record<string, unknown>
    const queue = (status.queue as Record<string, unknown>) ?? {}
    await route.fulfill({ response, json: { ...status, queue: { ...queue, failed: 1 } } })
  })
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')
  await page.locator('.failed-stat-btn').click()
  const list = page.getByRole('dialog', { name: 'Failed Analyses' })
  await expect(list).toBeVisible()
  return list
}

test('a failed analysis lists one line and opens the full error in its own dialog', async ({ page }) => {
  const list = await openFailedAnalyses(page)

  // The list carries only the first line of the stored error...
  const row = list.locator('button.failure-message', { hasText: 'Simulated failure' })
  await expect(row).toContainText('Simulated failure for e2e testing')
  await expect(row).not.toContainText('HTTP 404')

  // ...and clicking it opens everything, with what failed.
  await row.click()
  const detail = page.getByRole('dialog', { name: 'Analysis failed — Test Scratch' })
  await expect(detail).toBeVisible()
  await expect(detail.locator('pre.error-detail-text')).toHaveText(FULL_FAILURE)
  await expect(detail).toContainText('e2e-failed-upload')
  await expect(detail).toContainText('Retries')

  // Closing the details leaves the list open underneath.
  await detail.getByRole('button', { name: 'Close' }).click()
  await expect(detail).not.toBeVisible()
  await expect(list).toBeVisible()
})

test('the failure details dialog copies the whole error to the clipboard', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  const list = await openFailedAnalyses(page)
  await list.locator('button.failure-message', { hasText: 'Simulated failure' }).click()
  const detail = page.getByRole('dialog', { name: 'Analysis failed — Test Scratch' })

  await detail.getByRole('button', { name: /Copy error/ }).click()

  await expect(page.getByText('Error copied')).toBeVisible()
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(FULL_FAILURE)
})

// The two retry tests run after the ones above, which read the seeded
// failures: retrying takes a row off the list for good. The server has no
// AnalysisQueue, so a requeued clip just waits as pending.
test('retrying one failed analysis takes it off the list', async ({ page }) => {
  const list = await openFailedAnalyses(page)
  const rows = list.locator('.failure-row')
  await expect(rows).toHaveCount(2)
  const retryable = rows.filter({ hasText: 'Provider was offline' })

  await retryable.getByRole('button', { name: /^Retry the analysis/ }).click()

  await expect(page.getByText('Queued 1 clip for analysis')).toBeVisible()
  await expect(retryable).toHaveCount(0)
  await expect(rows).toHaveCount(1)
})

test('Retry All keeps a clip whose video is gone, and says why', async ({ page }) => {
  const list = await openFailedAnalyses(page)

  await list.getByRole('button', { name: 'Retry All' }).click()

  await expect(page.getByText('could not be retried: the video is no longer on disk')).toBeVisible()
  await expect(list.locator('.failure-row').filter({ hasText: 'Simulated failure' })).toHaveCount(1)
})

// The outcomes the seeded rows cannot produce, answered in place of the server
// so nothing on it changes.
test('a retry reports a mixed result, an empty one and a failure', async ({ page }) => {
  const answers = [
    { status: 200, json: { retried: 1, missing: 1 } },
    { status: 200, json: { retried: 0, missing: 0 } },
    { status: 400, json: { error: 'AI analysis not configured' } },
  ]
  await page.route('**/api/ai/queue/retry', (route) => route.fulfill(answers.shift()!))
  const list = await openFailedAnalyses(page)
  const retryAll = list.getByRole('button', { name: 'Retry All' })

  for (const message of [
    'Queued 1 clip for analysis. 1 clip could not be retried',
    'Nothing to retry',
    'AI analysis not configured',
  ]) {
    await retryAll.click()
    await expect(page.getByText(message)).toBeVisible()
  }
})

test('AI Analysis Configuration dialog toggles automatic analysis per camera and persists it', async ({ page }) => {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')

  await expect(page.getByText('cameras enabled for automatic analysis')).toBeVisible()
  await page.getByRole('button', { name: 'Configure Cameras' }).click()
  const dialog = page.getByRole('dialog', { name: 'AI Analysis Configuration' })
  await expect(dialog.getByText('Automatic analysis applies only to newly downloaded clips')).toBeVisible()

  const garageRow = dialog.locator('.camera-row', { has: page.locator('label[for="ai-analysis-garage"]') })
  await expect(garageRow).toContainText('Automatic analysis enabled')
  await page.locator('#ai-analysis-garage').click()
  await expect(garageRow).toContainText('Automatic analysis disabled')

  await dialog.getByRole('button', { name: 'Save Settings' }).click()
  await expect(page.getByText('AI analysis settings saved')).toBeVisible()

  await page.reload()
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.getByRole('button', { name: 'Configure Cameras' }).click()
  await expect(page.locator('.camera-row', { has: page.locator('label[for="ai-analysis-garage"]') })).toContainText(
    'Automatic analysis disabled',
  )
})

test('AI Usage tab shows the configured provider with zero usage recorded', async ({ page }) => {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="usage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="usage"]')

  await expect(page.getByText('AI Token Usage')).toBeVisible()
  const providerCard = page.locator('.p-card', { hasText: 'Current Provider' })
  await expect(providerCard.locator('.status-row', { hasText: 'Provider' })).toContainText('Ollama (Local/LAN)')
  await expect(providerCard.locator('.status-row', { hasText: 'Model' })).toContainText('llava')
  await expect(page.getByText('No analysis data yet')).toBeVisible()
})

// Must run after the AI Usage test above: it creates a real analysis_results
// row, which would make "No analysis data yet" false if it ran first.
// Declaration order is execution order here (workers: 1, no intra-file
// parallelism), same convention storage.spec.ts's own mutating test uses.
test('Test Analysis runs a real analysis against the most recent clip', async ({ page }) => {
  // Exercises AiConnectionCard's own runTest()/testResult rendering, a
  // different frontend entry point into the same real analyze_clip code
  // path ClipAiPanel's "Analyze Now" already covers from the clip modal.
  // The most recent seeded clip has no real file on disk, so the backend
  // stands in for its frame and the provider's reply (see e2e_fixtures.py's
  // stand_in_analysis); everything else is real.
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')

  await page.getByRole('button', { name: 'Test Analysis' }).click()
  // The first real analysis of an HA run can take longer than the default 5 s.
  // Giving up early retries it, and the usage test below then counts two.
  await expect(page.getByText('✓ AI is working!')).toBeVisible({ timeout: 20_000 })
  await expect(page.getByText('E2E stand-in analysis: nothing suspicious.')).toBeVisible()
})

// Continues from the Test Analysis test above (declaration order is
// execution order, workers: 1): that real analysis already recorded real
// usage stats for e2e-clip-000, so this reaches the populated stats grid /
// per-model / daily tables the "zero usage" test above (which runs before
// Test Analysis) can't.
test('AI Usage tab reflects the completed analysis, and Clear Stats resets it', async ({ page }) => {
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="usage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="usage"]')

  const statsGrid = page.locator('.usage-grid')
  await expect(statsGrid.locator('.usage-stat', { hasText: 'Clips Analyzed' }).locator('.num')).toHaveText('1')
  await expect(page.getByText('No analysis data yet')).toHaveCount(0)
  await expect(page.getByText('No analysis activity in the last 14 days')).toHaveCount(0)

  await page.getByRole('button', { name: '🗑 Clear Stats' }).click()
  await expect(page.getByText('Clear all AI usage stats')).toBeVisible()
  await page.getByRole('button', { name: 'Confirm' }).click()

  await expect(page.getByText('AI usage stats cleared')).toBeVisible()
  await expect(statsGrid.locator('.usage-stat', { hasText: 'Clips Analyzed' }).locator('.num')).toHaveText('0')
  await expect(page.getByText('No analysis data yet')).toBeVisible()
})

test('a failed Clear Stats says so instead of pretending the counters were reset', async ({ page }) => {
  // Deliberately runs after the test above, which has already cleared the
  // real counters — routing the DELETE to a 500 means this one changes
  // nothing server-side, so it cannot perturb anything that follows.
  await page.route('**/api/ai/usage', (route) =>
    route.request().method() === 'DELETE' ? route.fulfill({ status: 500, body: 'boom' }) : route.continue(),
  )
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="usage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="usage"]')

  await page.getByRole('button', { name: '🗑 Clear Stats' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Failed to clear usage stats')).toBeVisible()
})

test('Fetch Models handles an empty Ollama model list', async ({ page }) => {
  let fetchCount = 0
  await page.route('**/api/ai/models', async (route) => {
    fetchCount += 1
    await route.fulfill({
      contentType: 'application/json',
      body: JSON.stringify({ enabled: true, models: [] }),
    })
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')

  await page.getByRole('button', { name: '⟳ Fetch Models' }).click()
  expect(fetchCount).toBe(1)
  await page.locator('#ai-model-picker').click()
  await expect(page.getByRole('option')).toHaveCount(1)
  await expect(page.getByRole('option').first()).toContainText('Select a model')
})

test('Fetch Models lists installed local Ollama models with vision models first', async ({ page }) => {
  await mockAiProvider(page, 'ollama')
  let fetchCount = 0
  const localModels = [
    { name: 'qwen3-vl:4b', size: 3_295_636_135 },
    { name: 'qwen3.5:4b', size: 3_389_987_735 },
    { name: 'qwen2.5vl:3b', size: 3_200_621_688 },
    { name: 'llama3.2-vision:latest', size: 7_816_587_186 },
    { name: 'llava:7b', size: 4_733_363_377 },
    { name: 'moondream:latest', size: 1_738_451_197 },
    { name: 'deepcoder:14b', size: 8_988_113_141 },
    { name: 'gpt-oss:20b', size: 13_793_412_444 },
    { name: 'llama3.2:latest', size: 2_019_391_889 },
    { name: 'qwen3:8b', size: 5_225_388_164 },
    { name: 'nomic-embed-text:latest', size: 274_302_450 },
    { name: 'qwen2.5-coder:1.5b-base', size: 986_060_385 },
    { name: 'deepseek-v2:lite', size: 8_905_124_229 },
    { name: 'deepseek-coder-v2:latest', size: 8_905_126_121 },
    { name: 'qwen2.5-coder:14b', size: 8_988_124_298 },
    { name: 'qwen2.5-coder:7b', size: 4_683_085_561 },
  ]
  await page.route('**/api/ai/models', async (route) => {
    fetchCount += 1
    await route.fulfill({
      contentType: 'application/json',
      body: JSON.stringify({ enabled: true, models: localModels }),
    })
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')
  await expect(page.getByText('Provider:')).toContainText('Ollama (Local/LAN)')

  await page.getByRole('button', { name: '⟳ Fetch Models' }).click()
  await expect(page.locator('#ai-model-picker')).toContainText('qwen3-vl:4b')
  expect(fetchCount).toBe(1)

  await page.locator('#ai-model-picker').click()
  const options = page.getByRole('option')
  await expect(options).toHaveCount(localModels.length + 1)
  await expect(options.nth(1)).toContainText('qwen3-vl:4b')
  await expect(options.nth(1)).toContainText('⭐ Best')
  await expect(options.nth(2)).toContainText('qwen3.5:4b')
  await expect(options.nth(7)).toContainText('deepcoder:14b')
  await expect(options.nth(16)).toContainText('qwen2.5-coder:7b')
  const optionLabels = await options.allTextContents()
  for (const { name } of localModels) {
    expect(optionLabels.some((label) => label.includes(name))).toBe(true)
  }
})

test('Fetch Models shows recommended Ollama Cloud vision models', async ({ page }) => {
  await mockAiProvider(page, 'ollama_cloud')
  let fetchCount = 0
  await page.route('**/api/ai/models', async (route) => {
    fetchCount += 1
    await route.fulfill({
      contentType: 'application/json',
      body: JSON.stringify({
        enabled: true,
        models: [
          { name: 'gemma4:31b', recommended: true },
          { name: 'glm-5.3-flash', recommended: true },
        ],
      }),
    })
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')
  await expect(page.getByText('Provider:')).toContainText('Ollama Cloud')

  await page.getByRole('button', { name: '⟳ Fetch Models' }).click()
  await expect(page.getByText('Provider:')).toContainText('Ollama Cloud')
  await expect(page.locator('#ai-model-picker')).toContainText('gemma4:31b')
  expect(fetchCount).toBe(1)

  await page.locator('#ai-model-picker').click()
  const options = page.getByRole('option')
  await expect(options).toHaveCount(3)
  await expect(options.nth(1)).toContainText('gemma4:31b')
  await expect(options.nth(1)).toContainText('⭐ Best')
  await expect(options.nth(2)).toContainText('glm-5.3-flash')
  await expect(options.nth(2)).toContainText('⭐ Best')
})

test('AI Usage tab shows the right explanatory note for each remaining provider', async ({ page }) => {
  // Every other provider's own AI Usage test (above, and in
  // mocked-integrations.spec.ts) mounts with provider 'ollama' or
  // 'moondream_cloud' — this is the only place the other providers'
  // ProviderNote.vue text blocks get exercised at all.
  const providers = ['ollama_cloud', 'anthropic', 'openai', 'moondream_local', 'huggingface', 'replicate']
  const expectedText: Record<string, string> = {
    ollama_cloud: 'hosted Ollama service',
    anthropic: 'Anthropic (Claude) charges per token',
    openai: 'OpenAI charges per token',
    moondream_local: 'Moondream Local runs entirely on-device',
    huggingface: 'Hugging Face Inference Providers charges per token',
    replicate: 'Its API carries no prices',
  }

  for (const provider of providers) {
    await page.route('**/api/ai/usage', (route) =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          enabled: true,
          provider,
          model: 'test-model',
          total_analyses: 1,
          total_tokens: 0,
          total_escalations: 0,
          by_model: [],
          daily: [],
        }),
      }),
    )
    await page.goto('/?tab=library')
    await page.locator('.app-nav-tab[data-tab="usage"]').click()
    await page.waitForSelector('.app-nav-tab.active[data-tab="usage"]')
    await expect(page.getByText(expectedText[provider])).toBeVisible()
  }
})

// AiConnectionCard's escalation (tier 2) block only renders when the
// mounted status has an escalation_provider — the real standalone-server
// analyzer has none configured, so every test above (and the AI tab's
// default state) never touches it. Mocking /api/ai/status is the only way
// to reach it without a second real analyzer. (The online case, plus
// escalation fetch/copy, are already covered by mocked-integrations.spec.ts
// — "shows the escalation model as online..." and the fetch/copy steps
// inside "covers AI configuration, feedback, email alerts..." — so only the
// offline/fallback state is added here.)
test('the escalation tier shows the unreachable fallback note when offline', async ({ page }) => {
  await page.route('**/api/ai/status', async (route) => {
    const response = await route.fetch()
    const status = (await response.json()) as Record<string, unknown>
    await route.fulfill({
      response,
      json: { ...status, escalation_provider: 'anthropic', escalation_model: 'claude-test', escalation_online: false },
    })
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')

  await expect(page.getByText('🔴 unreachable — falling back to tier 1')).toBeVisible()
})

// The real server only lists a vision stage once something has tried to load
// its model, and the e2e backend has no ultralytics to fail with, so the
// failure notice is reached by adding the field to the real status response.
test('the AI connection card says when a vision model could not be loaded', async ({ page }) => {
  await page.route('**/api/ai/status', async (route) => {
    const response = await route.fetch()
    const status = (await response.json()) as Record<string, unknown>
    await route.fulfill({
      response,
      json: {
        ...status,
        vision_stages: [
          {
            stage: 'object detection',
            state: 'failed',
            detail: 'RuntimeError: download blocked',
            permanent: false,
            retry_in: 600,
          },
        ],
      },
    })
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')

  const notice = page.locator('.vision-stage-failed')
  await expect(notice).toContainText('Object detection could not load')
  await expect(notice).toContainText('RuntimeError: download blocked')
  await expect(notice).toContainText('tries again in 10 minutes')
})

// The unsupported-architecture state and the full idle->installing->failed/
// installed install flow are already covered by mocked-integrations.spec.ts
// ("shows the unsupported-architecture state...", "completes a mocked
// Moondream local install...", "shows the failed state..."). This is the one
// moondream scenario neither of those hits: arriving with the package
// already installed, which takes a genuinely different code path (the
// immediate provider watcher's `props.status.moondream_installed ? ... `
// branch) rather than pollMoondreamStatus()'s `if (s.installed)` branch the
// install-flow tests exercise instead.
test('moondream_local shows installed when already installed', async ({ page }) => {
  await page.route('**/api/ai/status', async (route) => {
    const response = await route.fetch()
    const status = (await response.json()) as Record<string, unknown>
    await route.fulfill({
      response,
      json: { ...status, provider: 'moondream_local', moondream_installed: true },
    })
  })
  await page.route('**/api/ai/moondream/install-status', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ arch_supported: true, installed: true }),
    }),
  )

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')

  await expect(page.getByText('✓ moondream installed')).toBeVisible()
})

test('the AI tab survives a backend that returns nothing for its queue', async ({ page }) => {
  // A 6.0.0 upgrade adds columns to analysis_queue; an install whose
  // database somehow answers with nothing at all (a proxy, a half-applied
  // migration) must still render the tab rather than a blank page, since
  // this is the tab a user would go to in order to notice the problem.
  await page.route('**/api/ai/queue', (route) => route.fulfill({ json: {} }))
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')
  await expect(page.getByText('AI Connection')).toBeVisible()
  await expect(page.getByText('Queue Status')).toBeVisible()
})

test('the AI tab says how old the longest-waiting clip is', async ({ page }) => {
  // The standalone server runs no analysis queue, so the queue is added to its answer.
  await page.route('**/api/ai/status', async (route) => {
    const response = await route.fetch()
    const status = (await response.json()) as Record<string, unknown>
    const oldest = new Date(Date.now() - 3 * 60 * 60_000 - 60_000).toISOString()
    await route.fulfill({ response, json: { ...status, queue: { pending: 4, oldest_pending: oldest } } })
  })
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await expect(page.getByText('The oldest waiting clip was recorded 3 hours ago.')).toBeVisible()
  // A status poll may still be in flight when the test ends.
  await page.unrouteAll({ behavior: 'ignoreErrors' })
})

test('the AI tab says how many clips were left unanalyzed', async ({ page }) => {
  // The standalone server runs no analysis queue, so the count is added to its answer.
  await page.route('**/api/ai/status', async (route) => {
    const response = await route.fetch()
    const status = (await response.json()) as Record<string, unknown>
    await route.fulfill({ response, json: { ...status, queue: { skipped: 7 } } })
  })
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await expect(page.getByText('7 older clips were not analyzed automatically.')).toBeVisible()
  // A status poll may still be in flight when the test ends.
  await page.unrouteAll({ behavior: 'ignoreErrors' })
})
