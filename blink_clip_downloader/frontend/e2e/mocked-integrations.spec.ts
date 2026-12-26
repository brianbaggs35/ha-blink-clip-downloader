import { appPathname, test, expect } from './coverage-fixtures'

type JsonValue = Record<string, unknown> | unknown[]

async function fulfillJson(route: import('@playwright/test').Route, body: JsonValue, status = 200) {
  await route.fulfill({
    status,
    contentType: 'application/json',
    body: JSON.stringify(body),
  })
}

async function patchAiStatus(page: import('@playwright/test').Page, patch: Record<string, unknown>) {
  await page.route('**/api/ai/status', async (route) => {
    if (route.request().method() !== 'GET') {
      await route.fallback()
      return
    }
    const response = await route.fetch()
    const status = (await response.json()) as Record<string, unknown>
    await route.fulfill({ response, json: { ...status, ...patch } })
  })
}

async function mockGDriveApi(
  page: import('@playwright/test').Page,
  options: {
    connected?: boolean
    uploadsPaused?: boolean
    pauseReason?: string
    failedCount?: number
    // false: connected, but no backup folder chosen yet (the folder browser shows inline).
    folderSelected?: boolean
    // Google stopped accepting the saved sign-in: not connected, but the account and folder are remembered.
    needsReauthorization?: boolean
  } = {},
) {
  let needsReauthorization = options.needsReauthorization ?? false
  let connected = (options.connected ?? true) && !needsReauthorization
  const folderSelected = options.folderSelected ?? true
  let connectPhase = 'idle'
  let uploadsPaused = options.uploadsPaused ?? false
  let pauseReason = options.pauseReason ?? ''
  // Enough rows to page through: the real list is routinely hundreds long
  // when a spell of Drive trouble has failed every queued clip at once.
  let failedUploads = Array.from({ length: options.failedCount ?? 1 }, (_unused, i) => ({
    clip_id: `e2e-failed-${i}`,
    camera: i % 2 === 0 ? 'Front Door' : 'Backyard',
    clip_path: `/share/blink-clips/e2e-failed-${i}.mp4`,
    error_message: 'mocked quota exceeded',
    completed_at: '2026-01-01T00:00:00Z',
  }))
  let folder = { id: 'folder-root', name: 'E2E Backups' }
  let folders = [
    { id: folder.id, name: folder.name, modified_time: '2026-01-01T00:00:00Z' },
    { id: 'folder-archive', name: 'Archive', modified_time: '' },
  ]

  await page.route('**/api/storage/gdrive/**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const method = request.method()

    if (appPathname(url.toString()) === '/api/storage/gdrive/settings' && method === 'GET') {
      await fulfillJson(route, { client_id: 'e2e-client', has_client_secret: true, backup_policy: 'archived_only' })
      return
    }
    if (appPathname(url.toString()) === '/api/storage/gdrive/settings' && method === 'PUT') {
      await fulfillJson(route, { saved: true })
      return
    }
    if (appPathname(url.toString()) === '/api/storage/gdrive/status') {
      await fulfillJson(route, {
        configured: true,
        connected,
        needs_reauthorization: needsReauthorization,
        account_email: connected || needsReauthorization ? 'e2e@example.com' : '',
        folder_id: (connected || needsReauthorization) && folderSelected ? folder.id : '',
        folder_name: (connected || needsReauthorization) && folderSelected ? folder.name : '',
        uploads_paused: uploadsPaused,
        pause_reason: pauseReason,
      })
      return
    }
    if (appPathname(url.toString()) === '/api/storage/gdrive/pause' && method === 'POST') {
      const body = JSON.parse(request.postData() ?? '{}') as { paused?: boolean }
      uploadsPaused = Boolean(body.paused)
      if (!uploadsPaused) pauseReason = ''
      await fulfillJson(route, { paused: uploadsPaused })
      return
    }
    if (appPathname(url.toString()) === '/api/storage/gdrive/connect' && method === 'POST') {
      connectPhase = 'pending'
      await fulfillJson(route, {
        phase: 'pending',
        user_code: 'E2E-CODE',
        verification_url: 'https://example.test/device',
        expires_in: 1800,
      })
      return
    }
    if (appPathname(url.toString()) === '/api/storage/gdrive/connect-status' && method === 'GET') {
      if (connectPhase === 'pending') {
        connectPhase = 'connected'
        connected = true
        needsReauthorization = false
      }
      await fulfillJson(route, connectPhase === 'connected' ? { phase: 'connected' } : { phase: connectPhase })
      return
    }
    if (appPathname(url.toString()) === '/api/storage/gdrive/quota') {
      await fulfillJson(route, {
        available: true,
        limit: 10_000_000_000,
        usage: 2_500_000_000,
        usage_in_drive: 2_500_000_000,
      })
      return
    }
    if (appPathname(url.toString()) === '/api/storage/gdrive/queue/failed/clear' && method === 'POST') {
      const body = JSON.parse(request.postData() ?? '{}') as { clip_id?: string }
      const before = failedUploads.length
      failedUploads = body.clip_id ? failedUploads.filter((f) => f.clip_id !== body.clip_id) : []
      await fulfillJson(route, { cleared: before - failedUploads.length })
      return
    }
    if (appPathname(url.toString()) === '/api/storage/gdrive/queue/failed') {
      const limit = Number(url.searchParams.get('limit') ?? 25)
      const offset = Number(url.searchParams.get('offset') ?? 0)
      await fulfillJson(route, {
        items: failedUploads.slice(offset, offset + limit),
        total: failedUploads.length,
      })
      return
    }
    if (appPathname(url.toString()) === '/api/storage/gdrive/queue') {
      await fulfillJson(route, {
        connected,
        uploads_paused: uploadsPaused,
        pause_reason: pauseReason,
        hold_off_reason: '',
        hold_off_seconds: 0,
        pending: 2,
        processing: 1,
        completed: 5,
        failed: failedUploads.length,
      })
      return
    }
    if (appPathname(url.toString()) === '/api/storage/gdrive/folders' && method === 'GET') {
      await fulfillJson(route, { folders })
      return
    }
    if (appPathname(url.toString()) === '/api/storage/gdrive/folders' && method === 'POST') {
      const body = request.postDataJSON() as { name: string }
      const newFolder = { id: 'folder-new', name: body.name, modified_time: '' }
      folders = [...folders, newFolder]
      await fulfillJson(route, newFolder)
      return
    }
    if (appPathname(url.toString()) === '/api/storage/gdrive/folder' && method === 'PUT') {
      const body = request.postDataJSON() as { folder_id: string; folder_name: string }
      folder = { id: body.folder_id, name: body.folder_name }
      await fulfillJson(route, { saved: true })
      return
    }
    if (appPathname(url.toString()) === '/api/storage/gdrive/retry' && method === 'POST') {
      await fulfillJson(route, { retried: 1 })
      return
    }
    if (appPathname(url.toString()) === '/api/storage/gdrive/backup-now' && method === 'POST') {
      await fulfillJson(route, { enqueued: 3 })
      return
    }
    if (appPathname(url.toString()) === '/api/storage/gdrive/upload' && method === 'POST') {
      await fulfillJson(route, { enqueued: 1 })
      return
    }
    if (appPathname(url.toString()) === '/api/storage/gdrive/disconnect' && method === 'POST') {
      connected = false
      await fulfillJson(route, { disconnected: true })
      return
    }
    await route.fallback()
  })
}

test('covers AI configuration, feedback, email alerts, and model-picker success states with stubs', async ({
  page,
}) => {
  await patchAiStatus(page, { smtp_configured: true })
  await page.route('**/api/notifications/test-email', (route) =>
    fulfillJson(route, { success: false, message: 'Mock SMTP rejected the test message' }),
  )
  await page.route('**/api/ai/feedback/stats', (route) =>
    fulfillJson(route, { total: 4, correct: 3, incorrect: 1, false_positive: 1, false_negative: 0 }),
  )
  await page.route('**/api/ai/suspicious*', (route) =>
    fulfillJson(route, {
      items: [
        {
          clip_id: 'e2e-clip-000',
          camera: 'Front Door',
          confidence: 0.82,
          summary: 'Mocked suspicious activity',
          analyzed_at: '2026-01-01T00:00:00Z',
        },
      ],
      total: 1,
    }),
  )
  await page.route('**/api/ai/feedback/e2e-clip-000', (route) => fulfillJson(route, { saved: true }))
  await page.route('**/api/ai/models', (route) =>
    fulfillJson(route, {
      enabled: true,
      models: [
        { name: 'llava:latest', size: 2_000_000_000 },
        { name: 'moondream', size: 1_000_000_000 },
      ],
    }),
  )
  await page.route('**/api/ai/models/escalation', (route) =>
    fulfillJson(route, { models: [{ name: 'llava:escalation', size: 3_000_000_000 }] }),
  )

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')

  await expect(page.getByText('1 false positive(s), 0 false negative(s) reported')).toBeVisible()
  const suspicious = page.locator('.p-card', { hasText: 'Mocked suspicious activity' })
  await expect(suspicious).toContainText('82%')
  await suspicious.locator('button[title="Correct"]').click()
  await expect(suspicious).toContainText('Thanks!')

  await page.locator('#suspicious-period-filter').click()
  await page.getByRole('option', { name: 'Today' }).click()
  await expect(suspicious).toBeVisible()

  await page.getByRole('button', { name: 'Configure Cameras' }).click()
  const configDialog = page.getByRole('dialog', { name: 'AI Analysis Configuration' })
  await expect(configDialog).toBeVisible()
  const firstCameraToggle = configDialog.locator('input[role="switch"]').nth(1)
  const initialEnabled = await firstCameraToggle.isChecked()
  await firstCameraToggle.click()
  await configDialog.getByRole('button', { name: 'Save Settings' }).click()
  await expect(page.getByText('AI analysis settings saved')).toBeVisible()

  await page.getByRole('button', { name: '✉️ Send Test Email' }).click()
  await expect(page.getByText('Mock SMTP rejected the test message')).toBeVisible()

  await page.getByRole('button', { name: '⟳ Fetch Models' }).click()
  await expect(page.locator('#ai-model-picker')).toContainText('llava:latest')
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'])
  await page.getByRole('button', { name: '📋 Copy' }).click()
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('llava:latest')

  await page.locator('.p-accordionheader', { hasText: 'Garage' }).click()
  await page.locator('#cam-prompt-Garage').fill('  Mocked garage prompt  ')
  await page.getByRole('button', { name: '💾 Save Camera Configs' }).click()
  await expect(page.getByText('Camera configs saved')).toBeVisible()

  await suspicious.click()
  const suspiciousModal = page.locator('.modal-bg.open')
  await expect(suspiciousModal).toBeVisible()
  await suspiciousModal.locator('.modal-close').click()

  await patchAiStatus(page, {
    escalation_provider: 'ollama',
    escalation_model: 'llava:escalation',
    escalation_online: false,
  })
  await page.reload()
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.getByRole('button', { name: '⟳ Fetch Escalation Models' }).click()
  await expect(page.locator('#ai-escalation-model-picker')).toContainText('llava:escalation')
  await page.getByRole('button', { name: '📋 Copy' }).last().click()
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('llava:escalation')

  await page.getByRole('button', { name: 'Configure Cameras' }).click()
  const restoreDialog = page.getByRole('dialog', { name: 'AI Analysis Configuration' })
  const restoreToggle = restoreDialog.locator('input[role="switch"]').nth(1)
  if ((await restoreToggle.isChecked()) !== initialEnabled) {
    await restoreToggle.click()
    await restoreDialog.getByRole('button', { name: 'Save Settings' }).click()
    await expect(page.getByText('AI analysis settings saved')).toBeVisible()
  } else {
    await restoreDialog.getByRole('button', { name: 'Cancel' }).click()
  }
})

// The AI panel's "📝 Prompt" debug button (ClipAiPanel.vue) and its
// PromptOverlay only ever show real content when ai_prompt_debug_enabled
// is on server-side *and* a clip was analyzed while it was on — neither is
// true for standalone_server.py's real ClipAnalyzer (pointed at an
// unreachable Ollama URL purely for its local, deterministic "no frames
// extracted"/network-failure fallbacks elsewhere in this suite, neither of
// which ever reaches the code path that actually records prompt_text).
// Mocked the same way Google Drive's connected state is above: a stub for
// the one response this environment can't produce for real, everything
// else (the button's own click handler, the overlay, the Escape-key
// priority chain) is the real application code.
test('the AI panel prompt-debug button shows the real prompt text sent to the model', async ({ page }) => {
  await patchAiStatus(page, { prompt_debug_enabled: true })
  await page.route('**/api/ai/results/e2e-clip-000', (route) =>
    fulfillJson(route, {
      clip_id: 'e2e-clip-000',
      camera: 'Front Door',
      model: 'llava:7b',
      response_text: 'A person walks up to the front door and rings the bell.',
      is_suspicious: false,
      confidence: 0.15,
      summary: 'Person at the door',
      frame_count: 4,
      analysis_duration: 1.4,
      analyzed_at: '2026-01-01T00:00:00Z',
      tokens_prompt: 512,
      tokens_completion: 64,
      anomaly_score: 0.1,
      escalation_model: '',
      escalation_tokens_prompt: 0,
      escalation_tokens_completion: 0,
      escalation_provider: '',
      prompt_text: 'You are a home security camera AI. Describe this clip. Camera: Front Door.',
      face_bypass_applied: false,
      face_bypass_names: '',
    }),
  )

  await page.goto('/?tab=library')
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  const modal = page.locator('.modal-bg.open')
  await modal.locator('.ai-panel-hdr').click()
  await expect(modal.getByText('Person at the door')).toBeVisible()

  await modal.getByRole('button', { name: '📝 Prompt' }).click()
  const promptOverlay = page.locator('.modal-bg.nested-overlay.open')
  await expect(promptOverlay.getByText('Prompt Sent to AI')).toBeVisible()
  await expect(promptOverlay.getByText('No prompt was recorded')).toHaveCount(0)
  await expect(promptOverlay.locator('pre')).toContainText('You are a home security camera AI')

  // The visible close (x) button and the Escape shortcut are two separate
  // code paths (PromptOverlay.vue's own @click handler vs.
  // useKeyboardShortcuts.ts's global listener) -- exercise both.
  await promptOverlay.locator('.modal-close').click()
  await expect(promptOverlay).toHaveCount(0)

  await modal.getByRole('button', { name: '📝 Prompt' }).click()
  await expect(promptOverlay.getByText('Prompt Sent to AI')).toBeVisible()

  // Escape closes just the prompt overlay, not the clip modal underneath it
  // (see useKeyboardShortcuts.ts's help -> prompt -> confirm priority chain).
  await page.keyboard.press('Escape')
  await expect(promptOverlay).toHaveCount(0)
  await expect(modal).toBeVisible()
})

test('explains when prompt debug was enabled after a clip was analyzed', async ({ page }) => {
  await patchAiStatus(page, { prompt_debug_enabled: true })
  await page.route('**/api/ai/results/e2e-clip-000', (route) =>
    fulfillJson(route, {
      clip_id: 'e2e-clip-000',
      camera: 'Front Door',
      model: 'llava:7b',
      response_text: 'A person walks up to the front door and rings the bell.',
      is_suspicious: false,
      confidence: 0.15,
      summary: 'Person at the door',
      frame_count: 4,
      analysis_duration: 1.4,
      analyzed_at: '2026-01-01T00:00:00Z',
      tokens_prompt: 512,
      tokens_completion: 64,
      anomaly_score: 0.1,
      escalation_model: '',
      escalation_tokens_prompt: 0,
      escalation_tokens_completion: 0,
      escalation_provider: '',
      prompt_text: '',
      face_bypass_applied: false,
      face_bypass_names: '',
    }),
  )

  await page.goto('/?tab=library')
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
  await page.locator('.clip-card[data-id="e2e-clip-000"]').click()
  const modal = page.locator('.modal-bg.open')
  await modal.locator('.ai-panel-hdr').click()
  await expect(modal.getByText('Person at the door')).toBeVisible()

  await modal.getByRole('button', { name: '📝 Prompt' }).click()
  const promptOverlay = page.locator('.modal-bg.nested-overlay.open')
  await expect(promptOverlay.getByText('No prompt was recorded')).toBeVisible()
  await expect(promptOverlay.locator('pre')).toHaveCount(0)
})

test('shows a successful mocked email alert result', async ({ page }) => {
  await patchAiStatus(page, { smtp_configured: true })
  await page.route('**/api/notifications/test-email', (route) =>
    fulfillJson(route, { success: true, message: 'Mock SMTP accepted the test message' }),
  )

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')
  await page.getByRole('button', { name: '✉️ Send Test Email' }).click()
  await expect(page.getByText('✓ Mock SMTP accepted the test message')).toBeVisible()
})

test('shows the unsupported-architecture state for mocked local Moondream', async ({ page }) => {
  await patchAiStatus(page, { provider: 'moondream_local', moondream_arch_supported: false })
  await page.route('**/api/ai/moondream/install-status', (route) =>
    fulfillJson(route, {
      installed: false,
      arch_supported: false,
      install_state: { status: 'unsupported' },
    }),
  )
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')
  await expect(page.getByText('moondream_local is not available on this architecture.')).toBeVisible()
})

test('completes a mocked Moondream local install through installing and installed states', async ({ page }) => {
  await patchAiStatus(page, {
    provider: 'moondream_local',
    moondream_arch_supported: true,
    moondream_installed: false,
  })
  // The component polls install-status once on mount (before any click), so
  // the mock must stay "not installed" until install is actually triggered
  // -- otherwise the initial "package not installed" state never renders.
  let installStarted = false
  await page.route('**/api/ai/moondream/install', (route) => {
    installStarted = true
    return fulfillJson(route, { status: 'installing' })
  })
  await page.route('**/api/ai/moondream/install-status', async (route) => {
    if (installStarted) {
      // A deliberate delay: startInstall() sets the optimistic "installing"
      // state, then immediately awaits this same endpoint again -- without
      // a delay here, both resolve fast enough that "installing" never
      // stays on screen long enough for the assertion below to catch it.
      await new Promise((resolve) => setTimeout(resolve, 300))
      await fulfillJson(route, { installed: true, arch_supported: true, install_state: { status: 'installed' } })
      return
    }
    await fulfillJson(route, { installed: false, arch_supported: true, install_state: { status: 'idle' } })
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')
  await expect(page.getByText('⚠ moondream package not installed')).toBeVisible()

  await page.getByRole('button', { name: '⬇ Install Moondream 0.5B' }).click()
  await expect(page.getByText('⏳ Installing… please wait')).toBeVisible()
  await expect(page.getByText('✓ moondream installed')).toBeVisible()
})

test('shows the failed state for a mocked local Moondream install, and Retry re-attempts it', async ({ page }) => {
  await patchAiStatus(page, {
    provider: 'moondream_local',
    moondream_arch_supported: true,
    moondream_installed: false,
  })
  // Same mount-time-poll consideration as the test above: stay "idle" until
  // install is actually triggered, then report the failure. A short delay
  // (same reasoning as the "installed" test above) keeps the optimistic
  // "installing" state on screen long enough for the retry assertion below
  // to reliably catch it, rather than racing past it.
  let installStarted = false
  await page.route('**/api/ai/moondream/install', (route) => {
    installStarted = true
    return fulfillJson(route, { status: 'installing' })
  })
  await page.route('**/api/ai/moondream/install-status', async (route) => {
    if (installStarted) {
      await new Promise((resolve) => setTimeout(resolve, 300))
      await fulfillJson(route, {
        installed: false,
        arch_supported: true,
        install_state: { status: 'failed', log: 'pip install moondream\nERROR: mocked failure' },
      })
      return
    }
    await fulfillJson(route, { installed: false, arch_supported: true, install_state: { status: 'idle' } })
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')

  await page.getByRole('button', { name: '⬇ Install Moondream 0.5B' }).click()
  await expect(page.getByText('✗ Installation failed')).toBeVisible()
  await expect(page.getByText('ERROR: mocked failure')).toBeVisible()

  await page.getByRole('button', { name: '↺ Retry Install' }).click()
  await expect(page.getByText('⏳ Installing… please wait')).toBeVisible()
})

test('AI tab Schedule card shows Active/Waiting for a configured schedule window', async ({ page }) => {
  // Every other AI-tab test leaves `queue.schedule_start`/`schedule_end`
  // unset, which renders AiStatusCards.vue's "Always active (no schedule
  // set)" string branch -- this is the only place the object-shaped
  // scheduleText branch (a configured window, both in and out of it) gets
  // exercised at all.
  const queueBase = { pending: 0, processing: 0, completed: 0, failed: 0 }
  await patchAiStatus(page, {
    queue: { ...queueBase, schedule_start: '08:00', schedule_end: '22:00', in_schedule: true },
  })
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')
  await expect(page.getByText('08:00 – 22:00')).toBeVisible()
  await expect(page.getByText('🟢 Active')).toBeVisible()

  await patchAiStatus(page, {
    queue: { ...queueBase, schedule_start: '08:00', schedule_end: '22:00', in_schedule: false },
  })
  await page.reload()
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')
  await expect(page.getByText('🔴 Waiting')).toBeVisible()
})

test("AI tab model picker marks OpenAI's recommended model as Best, not just the first result", async ({ page }) => {
  // No other e2e test ever sets provider to 'anthropic' or 'openai' on the
  // AI tab itself (only the AI Usage tab's ProviderNote gets those two
  // elsewhere) -- so isBestModel's openai-specific branch (by name, not by
  // list position) never runs at all otherwise.
  await patchAiStatus(page, { provider: 'openai', model: 'gpt-5.4-nano' })
  await page.route('**/api/ai/models', (route) =>
    fulfillJson(route, {
      enabled: true,
      models: [
        { name: 'gpt-4o-mini', size: 0 },
        { name: 'gpt-5.4-nano', size: 0 },
      ],
    }),
  )

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')
  await expect(page.getByText('Provider:')).toContainText('OpenAI')

  await page.getByRole('button', { name: '⟳ Fetch Models' }).click()
  await page.locator('#ai-model-picker').click()
  await expect(page.getByRole('option', { name: 'gpt-5.4-nano' })).toContainText('⭐ Best')
  await expect(page.getByRole('option', { name: 'gpt-4o-mini' })).not.toContainText('⭐ Best')
})

test('shows the escalation model as online, and a failed Test Analysis attempt', async ({ page }) => {
  await patchAiStatus(page, {
    escalation_provider: 'ollama',
    escalation_model: 'llava:escalation',
    escalation_online: true,
  })
  await page.route('**/api/ai/analyze/*', (route) => fulfillJson(route, { error: 'mocked analysis failure' }, 500))

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')
  await expect(page.getByText('🟢 online')).toBeVisible()

  await page.getByRole('button', { name: 'Test Analysis' }).click()
  await expect(page.getByText('Test failed: mocked analysis failure')).toBeVisible()
})

test('shows "(escalated)" next to a mocked escalated model row in the AI Usage breakdown', async ({ page }) => {
  await page.route('**/api/ai/usage', (route) =>
    fulfillJson(route, {
      enabled: true,
      provider: 'ollama',
      model: 'llava',
      total_analyses: 2,
      total_tokens_prompt: 80,
      total_tokens_completion: 20,
      total_tokens: 100,
      total_escalations: 1,
      total_escalation_tokens: 50,
      total_estimated_cost: 0.01,
      by_model: [
        { model: 'llava', analyses: 1, tokens_prompt: 40, tokens_completion: 10, escalated: false, cost: 0.005 },
        {
          model: 'llava:escalation',
          analyses: 1,
          tokens_prompt: 40,
          tokens_completion: 10,
          escalated: true,
          cost: 0.005,
        },
      ],
      daily: [],
    }),
  )

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="usage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="usage"]')
  // The models ring's legend names it too, so look in the table.
  await expect(page.locator('.usage-table').getByText('(escalated)')).toBeVisible()
})

test('covers AI analysis configuration load-error, retry, and empty states', async ({ page }) => {
  let cameraConfigReads = 0
  await page.route('**/api/ai/camera-configs', async (route) => {
    cameraConfigReads++
    if (cameraConfigReads === 1) {
      await fulfillJson(route, { error: 'mocked unavailable' }, 500)
      return
    }
    await fulfillJson(route, [])
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')
  await expect(page.getByText('Unable to load camera settings.')).toBeVisible()

  await page.getByRole('button', { name: 'Configure Cameras' }).click()
  const dialog = page.getByRole('dialog', { name: 'AI Analysis Configuration' })
  await expect(dialog).toContainText('Camera settings could not be loaded.')
  await dialog.getByRole('button', { name: 'Retry' }).click()
  await expect(dialog).toContainText('No cameras found. Download at least one clip first.')
})

test('exercises mocked Moondream fine-tuning controls without cloud credentials', async ({ page }) => {
  await patchAiStatus(page, { provider: 'moondream_cloud', smtp_configured: false })

  let finetunes: Array<{ finetune_id: string; name: string }> = []
  await page.route('**/api/ai/finetune**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const method = request.method()

    if (appPathname(url.toString()) === '/api/ai/finetune' && method === 'GET') {
      await fulfillJson(route, { enabled: true, finetunes })
      return
    }
    if (appPathname(url.toString()) === '/api/ai/finetune' && method === 'POST') {
      finetunes = [{ finetune_id: 'e2e-finetune', name: 'E2E Fine-tune' }]
      await fulfillJson(route, { finetune_id: 'e2e-finetune' })
      return
    }
    if (appPathname(url.toString()) === '/api/ai/finetune/e2e-finetune/train') {
      await fulfillJson(route, { trained: 2 })
      return
    }
    if (appPathname(url.toString()) === '/api/ai/finetune/e2e-finetune/save-checkpoint') {
      await fulfillJson(route, { saved: true })
      return
    }
    if (appPathname(url.toString()) === '/api/ai/finetune/e2e-finetune/checkpoints') {
      await fulfillJson(route, { enabled: true, checkpoints: [{ step: 4 }, { step: 8 }] })
      return
    }
    if (appPathname(url.toString()) === '/api/ai/finetune/e2e-finetune/activate') {
      await fulfillJson(route, { activated: true, model: 'e2e-finetune-step-8' })
      return
    }
    if (appPathname(url.toString()) === '/api/ai/finetune/e2e-finetune' && method === 'DELETE') {
      finetunes = []
      await fulfillJson(route, { deleted: true })
      return
    }
    await route.fallback()
  })
  await page.route('**/api/ai/feedback/untrained-count', (route) => fulfillJson(route, { count: 2 }))

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')

  const fineTuneCard = page.locator('.p-card').filter({ has: page.locator('h3', { hasText: 'Fine-Tuning' }) })
  await expect(fineTuneCard).toContainText('No fine-tunes yet')
  await fineTuneCard.locator('#finetune-new-name').fill('E2E Fine-tune')
  await fineTuneCard.getByRole('button', { name: '+ New Fine-tune' }).click()
  await expect(fineTuneCard).toContainText('E2E Fine-tune')

  await fineTuneCard.getByRole('button', { name: /Train from Feedback/ }).click()
  await expect(page.getByText('Trained 2 step(s)')).toBeVisible()
  await fineTuneCard.getByRole('button', { name: '💾 Save Checkpoint' }).click()
  await expect(page.getByText('Checkpoint saved')).toBeVisible()

  await fineTuneCard.getByRole('button', { name: 'Checkpoints' }).click()
  await expect(fineTuneCard).toContainText('Step 4')
  await fineTuneCard.getByRole('button', { name: 'Activate' }).last().click()
  await expect(page.getByText('Activated: e2e-finetune-step-8')).toBeVisible()
  await fineTuneCard.getByRole('button', { name: '← Back to fine-tunes' }).click()

  await fineTuneCard.locator('button').filter({ hasText: '🗑' }).click()
  await expect(page.getByText('Delete this fine-tune and all its checkpoints? This cannot be undone.')).toBeVisible()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Fine-tune deleted')).toBeVisible()
  await expect(fineTuneCard).toContainText('No fine-tunes yet')
})

test('pauses and resumes Drive uploads without disconnecting the account', async ({ page }) => {
  // Disconnect was the only way to stop uploading, and it throws away the
  // OAuth tokens and the chosen backup folder to achieve it.
  await mockGDriveApi(page)
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="storage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="storage"]')

  const connection = page.locator('.gdrive-connection-card')
  await expect(connection).toContainText('Uploads: Running')

  await connection.getByRole('button', { name: 'Pause Uploads' }).click()
  await expect(page.getByText('Drive uploads paused')).toBeVisible()
  await expect(connection).toContainText('Uploads: Paused')
  await expect(connection).toContainText('Queued clips stay queued')
  // Still connected, still pointed at the same folder.
  await expect(connection).toContainText('Connected as e2e@example.com')
  await expect(connection).toContainText('E2E Backups')

  await connection.getByRole('button', { name: 'Resume Uploads' }).click()
  await expect(page.getByText('Drive uploads resumed')).toBeVisible()
  await expect(connection).toContainText('Uploads: Running')
})

test('says Google stopped accepting the saved sign-in, and reconnecting keeps the backup folder', async ({ page }) => {
  // The sign-in used to be thrown away, folder and all, the moment Google
  // rejected it, with no word to the person that backups had stopped.
  await mockGDriveApi(page, { needsReauthorization: true })
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="storage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="storage"]')

  const connection = page.locator('.gdrive-connection-card')
  await expect(connection).toContainText("Google stopped accepting this add-on's saved sign-in")
  await expect(connection).toContainText('your backup folder (E2E Backups) is remembered')
  await expect(connection.getByRole('button', { name: 'Connect Google Drive', exact: true })).toHaveCount(0)

  await connection.getByRole('button', { name: 'Reconnect Google Drive' }).click()
  await expect(connection).toContainText('E2E-CODE')

  // Once Google accepts the new sign-in the card is back to normal, on the same folder.
  await expect(connection).toContainText('Connected as e2e@example.com', { timeout: 15_000 })
  await expect(connection).toContainText('E2E Backups')
  await expect(connection).not.toContainText('stopped accepting')
})

test('says why the queue paused itself when Drive is full, and resuming clears it', async ({ page }) => {
  // A full Drive used to mean uploads silently kept failing forever. Now
  // they stop, and the tab says so rather than looking broken.
  await mockGDriveApi(page, {
    uploadsPaused: true,
    pauseReason: 'Google Drive storage quota exceeded',
  })
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="storage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="storage"]')

  const connection = page.locator('.gdrive-connection-card')
  await expect(connection).toContainText('Google Drive storage quota exceeded — uploads paused automatically')
  await expect(connection).toContainText('press Resume Uploads')

  await connection.getByRole('button', { name: 'Resume Uploads' }).click()
  await expect(connection).toContainText('Uploads: Running')
  await expect(connection).not.toContainText('uploads paused automatically')
})

test('pages through a long failed-upload list, and clears it', async ({ page }) => {
  // The list used to render every failed clip in one unbounded column with
  // no pagination and no way to make any of them go away.
  await mockGDriveApi(page, { failedCount: 25 })
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="storage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="storage"]')

  const failed = page.locator('[data-testid="gdrive-failed"]')
  await expect(failed).toContainText('Failed Uploads (25)')
  // Ten on the page, not all twenty-five.
  await expect(failed.locator('.gdrive-failed-row')).toHaveCount(10)
  // One line for the one reason they share, rather than ten.
  await expect(failed).toContainText('mocked quota exceeded — 10 on this page')

  // Paginator page buttons are labelled "Page N"; stepping with Next Page
  // is what storage-archive-paging.spec.ts already does.
  await failed.getByRole('button', { name: 'Next Page' }).click()
  await failed.getByRole('button', { name: 'Next Page' }).click()
  await expect(failed.locator('.gdrive-failed-row')).toHaveCount(5)

  // Dismissing one row leaves the rest alone.
  await failed
    .getByRole('button', { name: /^Dismiss the failed upload/ })
    .first()
    .click()
  await expect(failed).toContainText('Failed Uploads (24)')

  await failed.getByRole('button', { name: 'Clear All' }).click()
  await expect(page.getByText(/Discard all 24 failed upload\(s\)/)).toBeVisible()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(page.getByText('Cleared 24 failed upload(s)')).toBeVisible()
  await expect(failed).toHaveCount(0)
})

test('deleting an archive says how many Google Drive backups went with it @standalone', async ({ page }) => {
  // Whether the backups actually went is the one part of this a user cannot
  // see from the Storage tab, and "Archive deleted" alone implied something
  // it might not have done. The DELETE is intercepted rather than let
  // through: every spec here shares one seeded database, so a real delete
  // would pull an archive out from under storage.spec.ts's own counts.
  await page.route('**/api/storage/archive?**', (route) =>
    route.request().method() === 'DELETE'
      ? route.fulfill({
          contentType: 'application/json',
          body: JSON.stringify({ deleted_clips: 2, gdrive_deleted: 2 }),
        })
      : route.continue(),
  )
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="storage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="storage"]')

  const panel = page.locator('.archive-panel').first()
  await panel.getByRole('button', { name: 'Delete archive' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()

  await expect(page.getByText("Archive deleted — 2 Google Drive backup(s) moved to Drive's trash")).toBeVisible()

  // Nothing was really deleted, so a reload puts the panel back — which is
  // also what keeps this test from disturbing the specs that follow it.
  await page.unroute('**/api/storage/archive?**')
  await page.reload()
  await page.locator('.app-nav-tab[data-tab="storage"]').click()
  await expect(page.locator('.archive-panel').first()).toBeVisible()
})

test('covers connected Google Drive, folder management, retries, and library upload with stubs', async ({ page }) => {
  await mockGDriveApi(page)
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="storage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="storage"]')

  const connection = page.locator('.gdrive-connection-card')
  await expect(connection).toContainText('Connected as e2e@example.com')
  await expect(connection).toContainText('25%')
  await expect(connection).toContainText('mocked quota exceeded')

  await connection.getByRole('button', { name: 'Retry', exact: true }).click()
  await expect(page.getByText('Retrying upload')).toBeVisible()
  await connection.getByRole('button', { name: 'Retry All Failed' }).click()
  await expect(page.getByText('Retrying 1 upload(s)')).toBeVisible()
  await connection.getByRole('button', { name: 'Back Up Existing Clips Now' }).click()
  await expect(page.getByText('Queued 3 clip(s) for backup')).toBeVisible()

  await connection.getByRole('button', { name: 'Change Folder' }).click()
  const folderDialog = page.getByRole('dialog', { name: 'Change Backup Folder' })
  await folderDialog.getByRole('button', { name: 'New Folder' }).click()
  const newFolderDialog = page.getByRole('dialog', { name: 'New Folder' })
  await newFolderDialog.locator('input').fill('New E2E Folder')
  await newFolderDialog.getByRole('button', { name: 'Create' }).click()
  await expect(page.getByText('Created folder "New E2E Folder"')).toBeVisible()
  await folderDialog.getByRole('button', { name: 'New E2E Folder' }).click()
  await expect(folderDialog.getByRole('navigation')).toContainText('New E2E Folder')
  await folderDialog.getByRole('link', { name: 'My Drive' }).click()
  await expect(folderDialog.getByRole('navigation')).not.toContainText('New E2E Folder')
  await folderDialog.getByRole('button', { name: 'New E2E Folder' }).click()
  await folderDialog.getByRole('button', { name: 'Use This Folder' }).click()
  await expect(page.getByText('Backup folder: New E2E Folder')).toBeVisible()

  // An in-SPA tab click, not page.goto('/?tab=library') -- a full navigation here would
  // reset the page's JS module state (and with it, this run's coverage
  // instrumentation counters) losing credit for everything exercised above,
  // for no behavioral difference (Library is the default tab either way).
  await page.locator('.app-nav-tab[data-tab="library"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="library"]')
  const firstClip = page.locator('.clip-card').first()
  await firstClip.locator('.sel-check').click()
  await page.getByRole('button', { name: '☁ Upload to Drive' }).click()
  const uploadDialog = page.getByRole('dialog', { name: /Upload 1 clip\(s\) to Google Drive/ })
  await expect(uploadDialog).toBeVisible()
  await uploadDialog.getByRole('button', { name: 'Select' }).first().click()
  await expect(page.getByText(/Queued 1 clip\(s\) for upload to/)).toBeVisible()

  await page.locator('.app-nav-tab[data-tab="storage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="storage"]')
  await page.locator('.gdrive-connection-card').getByRole('button', { name: 'Disconnect' }).click()
  await page.getByRole('button', { name: 'Confirm' }).click()
  await expect(
    page.locator('.gdrive-connection-card').getByRole('button', { name: 'Connect Google Drive' }),
  ).toBeVisible()
})

test('Refresh shows a folder made in another tab, without reloading the page', async ({ page }) => {
  await mockGDriveApi(page, { folderSelected: false })
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="storage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="storage"]')

  const connection = page.locator('.gdrive-connection-card')
  await expect(connection.getByRole('button', { name: 'E2E Backups' })).toBeVisible()
  await expect(connection.getByRole('button', { name: 'Made in another tab' })).toHaveCount(0)

  // Stands in for a folder created in another tab after this list loaded.
  await page.route('**/api/storage/gdrive/folders**', async (route) => {
    if (route.request().method() !== 'GET') {
      await route.fallback()
      return
    }
    await fulfillJson(route, {
      folders: [
        { id: 'folder-root', name: 'E2E Backups', modified_time: '2026-01-01T00:00:00Z' },
        { id: 'folder-archive', name: 'Archive', modified_time: '' },
        { id: 'folder-other-tab', name: 'Made in another tab', modified_time: '' },
      ],
    })
  })
  await connection.getByRole('button', { name: 'Refresh', exact: true }).click()
  await expect(page.getByText('Google Drive refreshed')).toBeVisible()
  await expect(connection.getByRole('button', { name: 'Made in another tab' })).toBeVisible()
})

test('completes a mocked Google Drive device-code connection', async ({ page }) => {
  await mockGDriveApi(page, { connected: false })
  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="storage"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="storage"]')

  const connection = page.locator('.gdrive-connection-card')
  await connection.getByRole('button', { name: 'Connect Google Drive' }).click()
  await expect(connection).toContainText('E2E-CODE')
  await expect(connection).toContainText('Waiting for confirmation')
  await page.waitForTimeout(3500)
  await expect(connection).toContainText('Connected as e2e@example.com')
})

test('shows the vehicle settings load failure from mocked API errors', async ({ page }) => {
  await page.route('**/api/vehicle/settings', (route) => fulfillJson(route, { error: 'mocked unavailable' }, 500))
  await page.route('**/api/ai/camera-configs', (route) => fulfillJson(route, { error: 'mocked unavailable' }, 500))

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="vehicles"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="vehicles"]')
  await expect(page.getByText('Failed to load vehicle settings')).toBeVisible()
})

test('shows the vehicle empty state when mocked APIs return no cameras', async ({ page }) => {
  await page.route('**/api/vehicle/settings', (route) => fulfillJson(route, { car_description: '' }))
  await page.route('**/api/ai/camera-configs', (route) => fulfillJson(route, []))

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="vehicles"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="vehicles"]')
  await expect(page.getByText('No cameras found. Download at least one clip first.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Save Camera Settings' })).toHaveCount(0)
})

// The three tests below cover the *save*-failure branches of the AI tab's
// Camera Configurations and both Vehicles-tab save actions -- the sibling
// *load*-failure states above (and library-modal.spec.ts's own real-backend
// coverage of the happy paths) leave these catch{} branches as the one gap:
// a real backend round trip has no easy way to make a single PUT fail
// without also breaking the GET each of these does first to re-read the
// latest camera list, so route()-mocking only the PUT (falling back to the
// real server for every GET) is the only practical way to reach them.

test('shows a failure toast when saving Camera Configs fails', async ({ page }) => {
  await page.route('**/api/ai/camera-configs', async (route) => {
    if (route.request().method() !== 'PUT') {
      await route.fallback()
      return
    }
    await fulfillJson(route, { error: 'mocked unavailable' }, 500)
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')
  await expect(page.getByText('Camera Configurations')).toBeVisible()

  await page.locator('.p-accordionheader', { hasText: 'Garage' }).click()
  await page.locator('#cam-desc-Garage').fill('should not persist')
  await page.getByRole('button', { name: '💾 Save Camera Configs' }).click()
  await expect(page.getByText('Failed to save camera configs')).toBeVisible()
})

test('shows a failure toast when saving the protected vehicle description fails', async ({ page }) => {
  await page.route('**/api/vehicle/settings', async (route) => {
    if (route.request().method() !== 'PUT') {
      await route.fallback()
      return
    }
    await fulfillJson(route, { error: 'mocked unavailable' }, 500)
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="vehicles"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="vehicles"]')

  await page.locator('#vehicle-description').fill('should not persist')
  await page.getByRole('button', { name: 'Save Description' }).click()
  await expect(page.getByText('Failed to save description')).toBeVisible()
})

test('shows a failure toast when saving Vehicles camera settings fails', async ({ page }) => {
  await page.route('**/api/ai/camera-configs', async (route) => {
    if (route.request().method() !== 'PUT') {
      await route.fallback()
      return
    }
    await fulfillJson(route, { error: 'mocked unavailable' }, 500)
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="vehicles"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="vehicles"]')

  await page.getByRole('button', { name: 'Save Camera Settings' }).click()
  await expect(page.getByText('Failed to save camera settings')).toBeVisible()
})

test('shows a failure toast when saving Security Feed settings fails', async ({ page }) => {
  await page.route('**/api/security-feed/settings', async (route) => {
    if (route.request().method() !== 'PUT') {
      await route.fallback()
      return
    }
    await fulfillJson(route, { error: 'mocked unavailable' }, 500)
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="securityfeed"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="securityfeed"]')

  await page.getByRole('button', { name: 'Customize' }).click()
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('Could not save Security Feed settings')).toBeVisible()
})

// The standalone server's seeded data has no suspicious clips at all (no
// analysis_results row is ever seeded with is_suspicious=true), so
// SuspiciousFeed.vue's item list, feedback buttons, and period filter are
// otherwise unreachable in this environment -- route-mock the read/write
// endpoints it hits, same "mock only what's unavailable, let everything
// else hit the real backend" approach as the rest of this file. clip_id
// 'e2e-clip-000' is a real distribution clip (library-modal.spec.ts's
// "opening a clip shows its real seeded metadata" already asserts its
// title/source/duration) so clicking through to the real clip modal shows
// genuine data, not a placeholder.

test('suspicious activity feed renders a mocked item and opens the real clip modal on click', async ({ page }) => {
  await page.route('**/api/ai/suspicious**', async (route) => {
    await fulfillJson(route, {
      items: [
        {
          clip_id: 'e2e-clip-000',
          camera: 'Front Door',
          confidence: 0.92,
          summary: 'A person lingered at the front door for several minutes.',
          analyzed_at: '2026-01-01T12:00:00Z',
        },
      ],
      total: 1,
    })
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')

  const item = page.locator('.p-card', { hasText: 'Front Door' }).filter({ hasText: '92%' })
  await expect(item).toContainText('A person lingered at the front door for several minutes.')

  await item.click()
  const modal = page.locator('.modal-bg.open')
  await expect(modal.locator('.modal-title')).toContainText('Front Door')
})

test('quick feedback on a suspicious item shows a thanks message and hides the buttons', async ({ page }) => {
  await page.route('**/api/ai/suspicious**', async (route) => {
    await fulfillJson(route, {
      items: [
        {
          clip_id: 'e2e-clip-001',
          camera: 'Backyard',
          confidence: 0.55,
          summary: 'Movement detected near the fence line.',
          analyzed_at: '2026-01-01T12:00:00Z',
        },
      ],
      total: 1,
    })
  })
  await page.route('**/api/ai/feedback/e2e-clip-001', async (route) => {
    await fulfillJson(route, { saved: true })
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')

  const item = page.locator('.p-card', { hasText: 'Backyard' })
  await item.locator('button[title="Correct"]').click()
  await expect(item.getByText('Thanks!')).toBeVisible()
  await expect(item.locator('button[title="Correct"]')).toHaveCount(0)
  await expect(item.locator('button[title="Incorrect"]')).toHaveCount(0)
})

test('changing the suspicious feed period re-fetches with the selected period', async ({ page }) => {
  const requestedPeriods: (string | null)[] = []
  await page.route('**/api/ai/suspicious**', async (route) => {
    const url = new URL(route.request().url())
    requestedPeriods.push(url.searchParams.get('period'))
    await fulfillJson(route, { items: [], total: 0 })
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="ai"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="ai"]')
  await expect.poll(() => requestedPeriods.length).toBeGreaterThan(0)
  expect(requestedPeriods.at(-1)).toBeNull()

  await page.locator('#suspicious-period-filter').click()
  await page.getByRole('option', { name: 'This week' }).click()

  await expect.poll(() => requestedPeriods.at(-1)).toBe('week')
})

// FaceBypassActivityCard's non-empty state (bypass totals/by-name tags/
// recent list, plus the separate reported-accuracy-issues feedback list) is
// otherwise unreachable here: the standalone server's face recognition is
// real (not mocked) and genuinely reports "no face detected" for every
// enrollment attempt (see biometrics.spec.ts's own note), so the bypass
// count can never actually become nonzero and no feedback report ever gets
// filed. Route-mock the two GETs this card makes; the Biometrics tab itself
// needs no extra unlocking here since standalone_server.py's
// is_face_recognition_available() patch applies globally, not per test.
test('face-bypass activity card renders bypass totals, by-name tags, and reported accuracy issues', async ({
  page,
}) => {
  await page.route('**/api/ai/faces/bypass-stats', async (route) => {
    await fulfillJson(route, {
      total_bypassed: 3,
      by_name: [
        { name: 'Alex E2E', count: 2 },
        { name: 'Jordan E2E', count: 1 },
      ],
      recent: [
        {
          clip_id: 'e2e-clip-000',
          camera: 'Front Door',
          face_bypass_names: 'Alex E2E',
          analyzed_at: '2026-01-01T12:00:00Z',
        },
      ],
    })
  })
  await page.route('**/api/ai/faces/feedback', async (route) => {
    await fulfillJson(route, [
      {
        clip_id: 'e2e-clip-001',
        camera: 'Backyard',
        report_type: 'false_positive',
        note: 'That was the mail carrier, not Alex.',
        person_name: 'Alex E2E',
        created_at: '2026-01-01T13:00:00Z',
      },
    ])
  })

  await page.goto('/?tab=library')
  await page.locator('.app-nav-tab[data-tab="biometrics"]').click()
  await page.waitForSelector('.app-nav-tab.active[data-tab="biometrics"]')

  const card = page.locator('.bypass-activity-card')
  await expect(card.locator('.bypass-total')).toHaveText('3')
  await expect(card.getByText('Alex E2E × 2')).toBeVisible()
  await expect(card.getByText('Jordan E2E × 1')).toBeVisible()
  await expect(card).toContainText('Alex E2E')
  await expect(card).toContainText('Front Door')

  await expect(card.getByText('Wrong match')).toBeVisible()
  await expect(card).toContainText('That was the mail carrier, not Alex.')
})
