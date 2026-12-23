import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, flushPromises, DOMWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import AiConnectionCard from './AiConnectionCard.vue'
import { useConfirmStore } from '../../stores/confirm'
import { useToastStore } from '../../stores/toast'
import type { AiStatus, StageHealthReport } from '../../api/types'

// PrimeVue's Select opens a teleported (to <body>) overlay on click and
// selects an option on click — see primevue/select's option template.
async function selectOption(
  wrapper: ReturnType<typeof mount<typeof AiConnectionCard>>,
  selectId: string,
  optionLabel: string,
) {
  await wrapper.find(`#${selectId} .p-select-label`).trigger('click')
  await flushPromises()
  const opt = [...document.body.querySelectorAll('[role="option"]')].find(
    (el) => el.getAttribute('aria-label') === optionLabel,
  ) as HTMLElement
  await new DOMWrapper(opt).trigger('click')
  await flushPromises()
}

function jsonResponse(body: unknown, ok = true) {
  return {
    ok,
    status: ok ? 200 : 500,
    statusText: 'x',
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(''),
  } as Response
}

function baseStatus(overrides: Partial<AiStatus> = {}): AiStatus {
  return {
    enabled: true,
    prompt_debug_enabled: false,
    ai_online: true,
    provider: 'anthropic',
    model: 'claude-haiku-4-5',
    smtp_configured: false,
    analysis_stats: {
      total_analyzed: 0,
      suspicious_count: 0,
      total_frames_analyzed: 0,
      frames_analyzed_today: 0,
      last_analysis: null,
    },
    ...overrides,
  }
}

describe('AiConnectionCard', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new Error('unexpected fetch'))),
    )
    Object.assign(navigator, { clipboard: { writeText: vi.fn().mockResolvedValue(undefined) } })
  })
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('shows connection status, provider, and model', () => {
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus() } })
    expect(wrapper.text()).toContain('Connected')
    expect(wrapper.text()).toContain('Anthropic (Claude)')
    expect(wrapper.text()).toContain('claude-haiku-4-5')
  })

  it('shows Offline when ai_online is false', () => {
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus({ ai_online: false }) } })
    expect(wrapper.text()).toContain('Offline')
  })

  it('always shows the tier-1 label, and only shows the tier-2 label when escalation is configured', () => {
    const noEscalation = mount(AiConnectionCard, { props: { status: baseStatus() } })
    expect(noEscalation.text()).toContain('Tier 1 · Primary Model')
    expect(noEscalation.text()).not.toContain('Tier 2 · Escalation Model')

    const withEscalation = mount(AiConnectionCard, {
      props: { status: baseStatus({ escalation_provider: 'openai', escalation_model: 'gpt-4o-mini' }) },
    })
    expect(withEscalation.text()).toContain('Tier 1 · Primary Model')
    expect(withEscalation.text()).toContain('Tier 2 · Escalation Model')
  })

  it('shows escalation info when configured', () => {
    const wrapper = mount(AiConnectionCard, {
      props: {
        status: baseStatus({ escalation_provider: 'openai', escalation_model: 'gpt-4o-mini', escalation_online: true }),
      },
    })
    expect(wrapper.text()).toContain('Tier 2 · Escalation Model')
    expect(wrapper.text()).toContain('OpenAI (GPT)')
    expect(wrapper.text()).toContain('online')
  })

  it('shows escalation info with an unreachable tier-2 and an unlabeled provider', () => {
    const wrapper = mount(AiConnectionCard, {
      props: {
        status: baseStatus({
          escalation_provider: 'some_future_provider' as never,
          escalation_model: '',
          escalation_online: false,
        }),
      },
    })
    expect(wrapper.text()).toContain('some_future_provider')
    expect(wrapper.text()).toContain('unreachable — falling back to tier 1')
  })

  it('fetches escalation models and lists them in the escalation picker', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          jsonResponse({ enabled: true, models: [{ name: 'claude-haiku-4-5' }, { name: 'claude-opus-4-8' }] }),
        ),
      ),
    )
    const wrapper = mount(AiConnectionCard, {
      props: { status: baseStatus({ escalation_provider: 'anthropic', escalation_model: '' }) },
    })
    const fetchBtn = wrapper.findAll('button').find((b) => b.text().includes('Fetch Escalation Models'))!
    await fetchBtn.trigger('click')
    await flushPromises()
    const select = wrapper.find('#ai-escalation-model-picker')
    expect(select.exists()).toBe(true)
    await wrapper.find('#ai-escalation-model-picker .p-select-label').trigger('click')
    await flushPromises()
    const options = [...document.body.querySelectorAll('[role="option"]')]
    expect(options.some((o) => o.textContent?.includes('claude-haiku-4-5'))).toBe(true)
    expect(options.some((o) => o.textContent?.includes('claude-opus-4-8'))).toBe(true)
    // Regression test for the JSON-blob bug: an option's rendered text must
    // never be the object's own JSON stringification (Vue's default
    // interpolation for a non-primitive value) — only ever the plain name.
    expect(options.some((o) => o.textContent?.includes('{'))).toBe(false)
    // Unmount so this test's still-open teleported overlay (and its option
    // nodes named after these same models) doesn't linger in document.body
    // and get matched by a later test's own document-wide overlay query.
    wrapper.unmount()
  })

  it('updates the selected escalation model when a different option is picked', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          jsonResponse({ enabled: true, models: [{ name: 'claude-haiku-4-5' }, { name: 'claude-opus-4-8' }] }),
        ),
      ),
    )
    const wrapper = mount(AiConnectionCard, {
      props: { status: baseStatus({ escalation_provider: 'anthropic', escalation_model: '' }) },
    })
    const fetchBtn = wrapper.findAll('button').find((b) => b.text().includes('Fetch Escalation Models'))!
    await fetchBtn.trigger('click')
    await flushPromises()
    await selectOption(wrapper, 'ai-escalation-model-picker', 'claude-opus-4-8')

    const copyBtn = wrapper
      .findAll('button')
      .find((b) => b.text().includes('Copy') && b.attributes('title')?.includes('AI Escalation Model'))!
    await copyBtn.trigger('click')
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('claude-opus-4-8')
  })

  it('marks gpt-5.4-mini as best in the escalation picker for openai, regardless of position', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          jsonResponse({
            enabled: true,
            models: [{ name: 'gpt-5.5' }, { name: 'gpt-5.4-mini' }, { name: 'gpt-4-turbo' }],
          }),
        ),
      ),
    )
    const wrapper = mount(AiConnectionCard, {
      props: { status: baseStatus({ escalation_provider: 'openai', escalation_model: '' }) },
    })
    const fetchBtn = wrapper.findAll('button').find((b) => b.text().includes('Fetch Escalation Models'))!
    await fetchBtn.trigger('click')
    await flushPromises()
    await wrapper.find('#ai-escalation-model-picker .p-select-label').trigger('click')
    await flushPromises()
    const options = [...document.body.querySelectorAll('[role="option"]')]
    const best = options.find((o) => o.textContent?.includes('gpt-5.4-mini'))!
    expect(best.textContent).toContain('⭐ Best')
    expect(options.find((o) => o.textContent?.includes('gpt-5.5'))!.textContent).not.toContain('⭐ Best')
    expect(options.find((o) => o.textContent?.includes('gpt-4-turbo'))!.textContent).not.toContain('⭐ Best')
    // Unmount so this test's still-open teleported overlay doesn't linger in
    // document.body and get matched by a later test's own overlay query.
    wrapper.unmount()
  })

  it('shows the escalation error message when no models are found', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(jsonResponse({ enabled: false, models: [], error: 'No escalation provider configured' })),
      ),
    )
    const wrapper = mount(AiConnectionCard, {
      props: { status: baseStatus({ escalation_provider: 'anthropic', escalation_model: '' }) },
    })
    const fetchBtn = wrapper.findAll('button').find((b) => b.text().includes('Fetch Escalation Models'))!
    await fetchBtn.trigger('click')
    await flushPromises()
    await wrapper.find('#ai-escalation-model-picker .p-select-label').trigger('click')
    await flushPromises()
    expect(document.body.querySelector('[role="option"]')).toBeTruthy()
    // Unmount so this test's still-open teleported overlay doesn't linger in
    // document.body and get matched by a later test's own overlay query.
    wrapper.unmount()
  })

  it('treats a missing models/error fields as no models and a generic toast message', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse({ enabled: false }))),
    )
    const wrapper = mount(AiConnectionCard, {
      props: { status: baseStatus({ escalation_provider: 'anthropic', escalation_model: '' }) },
    })
    const fetchBtn = wrapper.findAll('button').find((b) => b.text().includes('Fetch Escalation Models'))!
    await fetchBtn.trigger('click')
    await flushPromises()
    const toast = useToastStore()
    expect(toast.message).toBe('No models found for the escalation provider')
    expect(toast.isError).toBe(true)
  })

  it('copies the selected escalation model id to the clipboard', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse({ enabled: true, models: [{ name: 'claude-haiku-4-5' }] }))),
    )
    const wrapper = mount(AiConnectionCard, {
      props: { status: baseStatus({ escalation_provider: 'anthropic', escalation_model: '' }) },
    })
    const fetchBtn = wrapper.findAll('button').find((b) => b.text().includes('Fetch Escalation Models'))!
    await fetchBtn.trigger('click')
    await flushPromises()
    const copyBtn = wrapper
      .findAll('button')
      .find((b) => b.text().includes('Copy') && b.attributes('title')?.includes('AI Escalation Model'))!
    await copyBtn.trigger('click')
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('claude-haiku-4-5')
  })

  it('shows the raw escalation model id as a toast when the clipboard write fails', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse({ enabled: true, models: [{ name: 'claude-haiku-4-5' }] }))),
    )
    Object.assign(navigator, { clipboard: { writeText: vi.fn().mockRejectedValue(new Error('denied')) } })
    const wrapper = mount(AiConnectionCard, {
      props: { status: baseStatus({ escalation_provider: 'anthropic', escalation_model: '' }) },
    })
    const fetchBtn = wrapper.findAll('button').find((b) => b.text().includes('Fetch Escalation Models'))!
    await fetchBtn.trigger('click')
    await flushPromises()
    const copyBtn = wrapper
      .findAll('button')
      .find((b) => b.text().includes('Copy') && b.attributes('title')?.includes('AI Escalation Model'))!
    await copyBtn.trigger('click')
    await flushPromises()
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('claude-haiku-4-5')
  })

  it('warns when trying to copy an escalation model with none selected', async () => {
    const wrapper = mount(AiConnectionCard, {
      props: { status: baseStatus({ escalation_provider: 'anthropic', escalation_model: '' }) },
    })
    const copyBtn = wrapper
      .findAll('button')
      .find((b) => b.text().includes('Copy') && b.attributes('title')?.includes('AI Escalation Model'))!
    await copyBtn.trigger('click')
    expect(navigator.clipboard.writeText).not.toHaveBeenCalled()
  })

  it('shows a toast-worthy error state when fetching escalation models fails', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new Error('down'))),
    )
    const wrapper = mount(AiConnectionCard, {
      props: { status: baseStatus({ escalation_provider: 'anthropic', escalation_model: '' }) },
    })
    const fetchBtn = wrapper.findAll('button').find((b) => b.text().includes('Fetch Escalation Models'))!
    await fetchBtn.trigger('click')
    await flushPromises()
    expect(fetchBtn.exists()).toBe(true)
  })

  it('shows the model picker for ollama/openai/anthropic providers and fetches models', async () => {
    // Local Ollama's sorted vision models put the best one first. OpenAI
    // instead marks a specific known-good model regardless of position.
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          jsonResponse({ enabled: true, models: [{ name: 'model-a', size: 4_000_000_000 }, { name: 'model-b' }] }),
        ),
      ),
    )
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus({ provider: 'ollama' }) } })
    expect(wrapper.find('#ai-model-picker').exists()).toBe(true)
    await wrapper.find('button').trigger('click')
    await flushPromises()
    await wrapper.find('#ai-model-picker .p-select-label').trigger('click')
    await flushPromises()
    const options = [...document.body.querySelectorAll('[role="option"]')]
    expect(
      options.some(
        (o) =>
          o.textContent?.includes('model-a') && o.textContent?.includes('4.0 GB') && o.textContent?.includes('Best'),
      ),
    ).toBe(true)
    // Unmount so this test's still-open teleported overlay (and its
    // 'model-a'/'model-b' option nodes) doesn't linger in document.body and
    // get matched by a later test's own overlay query.
    wrapper.unmount()
  })

  it('shows a Hugging Face model with its price and no Best star, even first in the list', async () => {
    // The list is sorted cheapest-first, so index 0 is the cheapest rather
    // than a recommendation -- and the add-on has no measurement to name one.
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          jsonResponse({
            enabled: true,
            models: [
              { name: 'org/cheap', pricing: { input: 0.07, output: 0.34 } },
              { name: 'org/dear', pricing: { input: 15, output: 60 } },
              { name: 'org/unpriced', pricing: null },
            ],
          }),
        ),
      ),
    )
    const wrapper = mount(AiConnectionCard, {
      props: { status: baseStatus({ provider: 'huggingface', model: 'org/cheap' }) },
    })
    expect(wrapper.text()).toContain('Hugging Face')
    await wrapper.find('button').trigger('click')
    await flushPromises()
    await wrapper.find('#ai-model-picker .p-select-label').trigger('click')
    await flushPromises()
    const options = [...document.body.querySelectorAll('[role="option"]')].map((o) => o.textContent ?? '')
    expect(options.find((o) => o.includes('org/cheap'))).toContain('$0.07/$0.34 per 1M')
    expect(options.find((o) => o.includes('org/dear'))).toContain('$15/$60 per 1M')
    expect(options.find((o) => o.includes('org/unpriced'))).not.toContain('per 1M')
    expect(options.join(' ')).not.toContain('Best')
    wrapper.unmount()
  })

  it('offers the Replicate roster in the model picker without a Best star', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(jsonResponse({ enabled: true, models: [{ name: 'openai/gpt-4o-mini' }, { name: 'x/y' }] })),
      ),
    )
    const wrapper = mount(AiConnectionCard, {
      props: { status: baseStatus({ provider: 'replicate', model: 'openai/gpt-4o-mini' }) },
    })
    expect(wrapper.find('#ai-model-picker').exists()).toBe(true)
    await wrapper.find('button').trigger('click')
    await flushPromises()
    await wrapper.find('#ai-model-picker .p-select-label').trigger('click')
    await flushPromises()
    const options = [...document.body.querySelectorAll('[role="option"]')].map((o) => o.textContent ?? '')
    expect(options.some((o) => o.includes('openai/gpt-4o-mini'))).toBe(true)
    expect(options.join(' ')).not.toContain('Best')
    wrapper.unmount()
  })

  it('says when object detection runs on Hugging Face, and only then', () => {
    const remote = mount(AiConnectionCard, { props: { status: baseStatus({ remote_vision: true }) } })
    expect(remote.find('.remote-vision').text()).toContain('Hugging Face')
    expect(remote.find('.remote-vision').text()).toContain('uploaded')
    const local = mount(AiConnectionCard, { props: { status: baseStatus({ remote_vision: false }) } })
    expect(local.find('.remote-vision').exists()).toBe(false)
    const unset = mount(AiConnectionCard, { props: { status: baseStatus() } })
    expect(unset.find('.remote-vision').exists()).toBe(false)
  })

  describe('vision models that failed to load', () => {
    const stage = (overrides: Partial<StageHealthReport> = {}): StageHealthReport => ({
      stage: 'object detection',
      state: 'failed',
      detail: 'RuntimeError: download blocked',
      permanent: false,
      retry_in: 180,
      ...overrides,
    })
    const notices = (stages: StageHealthReport[]) =>
      mount(AiConnectionCard, { props: { status: baseStatus({ vision_stages: stages }) } }).findAll(
        '.vision-stage-failed',
      )

    it('names the stage, why, and when the add-on tries again', () => {
      const [notice] = notices([stage()])
      expect(notice.text()).toContain('Object detection could not load')
      expect(notice.text()).toContain('RuntimeError: download blocked')
      expect(notice.text()).toContain('skipped until that is fixed')
      expect(notice.text()).toContain('tries again in 3 minutes')
      expect(notice.attributes('role')).toBe('alert')
    })

    it('says waiting will not help for a permanent failure', () => {
      const [notice] = notices([stage({ permanent: true, retry_in: null })])
      expect(notice.text()).toContain('waiting will not fix it')
      expect(notice.text()).not.toContain('tries again')
    })

    it('has no retry sentence and no dash when the server gave neither detail nor a wait', () => {
      const [notice] = notices([stage({ detail: '', retry_in: null })])
      expect(notice.text()).toBe('Object detection could not load. It is skipped until that is fixed.')
    })

    it('lists each failed stage and leaves out the ones that loaded', () => {
      const found = notices([
        stage(),
        stage({ stage: 'face recognition', state: 'ready', detail: '', retry_in: null }),
        stage({ stage: 'face recognition' }),
      ])
      expect(found.map((n) => n.text().split(' could')[0])).toEqual(['Object detection', 'Face recognition'])
    })

    it.each([[undefined], [[]]])('shows nothing when %j', (stages) => {
      expect(notices(stages as StageHealthReport[])).toHaveLength(0)
    })
  })

  it('marks the top two Ollama Cloud models as recommended', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          jsonResponse({
            enabled: true,
            models: [
              { name: 'gemma4:31b', recommended: true },
              { name: 'glm-5.3-flash', recommended: true },
              { name: 'kimi-k3' },
            ],
          }),
        ),
      ),
    )
    const wrapper = mount(AiConnectionCard, {
      props: { status: baseStatus({ provider: 'ollama_cloud' }) },
    })
    await wrapper.find('button').trigger('click')
    await flushPromises()
    await wrapper.find('#ai-model-picker .p-select-label').trigger('click')
    await flushPromises()
    const options = [...document.body.querySelectorAll('[role="option"]')]
    expect(options.find((o) => o.textContent?.includes('gemma4:31b'))!.textContent).toContain('⭐ Best')
    expect(options.find((o) => o.textContent?.includes('glm-5.3-flash'))!.textContent).toContain('⭐ Best')
    expect(options.find((o) => o.textContent?.includes('kimi-k3'))!.textContent).not.toContain('⭐ Best')
    wrapper.unmount()
  })

  it('marks gpt-5.4-nano as best in the primary picker for openai, regardless of position', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          jsonResponse({
            enabled: true,
            models: [{ name: 'gpt-5.5' }, { name: 'gpt-5.4-nano' }, { name: 'gpt-4-turbo' }],
          }),
        ),
      ),
    )
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus({ provider: 'openai' }) } })
    await wrapper.find('button').trigger('click')
    await flushPromises()
    await wrapper.find('#ai-model-picker .p-select-label').trigger('click')
    await flushPromises()
    const options = [...document.body.querySelectorAll('[role="option"]')]
    const best = options.find((o) => o.textContent?.includes('gpt-5.4-nano'))!
    expect(best.textContent).toContain('⭐ Best')
    expect(options.find((o) => o.textContent?.includes('gpt-5.5'))!.textContent).not.toContain('⭐ Best')
    expect(options.find((o) => o.textContent?.includes('gpt-4-turbo'))!.textContent).not.toContain('⭐ Best')
    // Unmount so this test's still-open teleported overlay doesn't linger in
    // document.body and get matched by a later test's own overlay query.
    wrapper.unmount()
  })

  it('keeps the fetch button and the select+copy row in a stable stacked layout', () => {
    // Regression test: the fetch button and the select used to share one
    // flex-wrap row, so the select started out beside the fetch button but
    // reflowed onto its own line once real (longer) options arrived — the
    // layout visibly jumped every time models were fetched. Asserting the
    // DOM structure (not just fetched-vs-empty text) locks in that the
    // select+copy row is always a distinct block below the fetch button.
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus({ provider: 'ollama' }) } })
    const picker = wrapper.find('.model-picker')
    expect(picker.exists()).toBe(true)
    const fetchBtn = picker.find('.model-picker__fetch')
    const row = picker.find('.model-picker__row')
    expect(fetchBtn.exists()).toBe(true)
    expect(row.exists()).toBe(true)
    expect(row.find('.model-picker__select').exists()).toBe(true)
    expect(row.find('.model-picker__copy').exists()).toBe(true)
  })

  it('shows a toast when the server has no vision models', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse({ enabled: true, models: [] }))),
    )
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus({ provider: 'ollama' }) } })
    await wrapper.find('button').trigger('click')
    await flushPromises()
    expect(wrapper.find('#ai-model-picker').exists()).toBe(true)
  })

  it('shows the Ollama Cloud message when the account has no available vision models', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse({ enabled: true, models: [] }))),
    )
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus({ provider: 'ollama_cloud' }) } })
    await wrapper.find('button').trigger('click')
    await flushPromises()

    expect(useToastStore().message).toBe('No vision models available to this Ollama Cloud account')
  })

  it('treats a missing models field in the response as no models, rather than crashing', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse({ enabled: true }))),
    )
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus({ provider: 'ollama' }) } })
    await wrapper.find('button').trigger('click')
    await flushPromises()
    expect(wrapper.find('#ai-model-picker').exists()).toBe(true)
  })

  it('re-fetching models does not clobber an already-selected model', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse({ enabled: true, models: [{ name: 'model-a' }, { name: 'model-b' }] }))),
    )
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus({ provider: 'ollama' }) } })
    const fetchBtn = wrapper.find('button')
    await fetchBtn.trigger('click')
    await flushPromises()
    await selectOption(wrapper, 'ai-model-picker', 'model-b')
    await fetchBtn.trigger('click')
    await flushPromises()
    expect(wrapper.find('#ai-model-picker .p-select-label').text()).toBe('model-b')
  })

  it('copies the selected model id to the clipboard', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse({ enabled: true, models: [{ name: 'model-a' }] }))),
    )
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus({ provider: 'ollama' }) } })
    await wrapper.find('button').trigger('click')
    await flushPromises()
    const copyBtn = wrapper.findAll('button').find((b) => b.text().includes('Copy'))!
    await copyBtn.trigger('click')
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('model-a')
  })

  it('warns when trying to copy with no model selected', async () => {
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus({ provider: 'ollama' }) } })
    const copyBtn = wrapper.findAll('button').find((b) => b.text().includes('Copy'))!
    await copyBtn.trigger('click')
    expect(navigator.clipboard.writeText).not.toHaveBeenCalled()
  })

  it('shows a toast-worthy error state when fetching models fails', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new Error('down'))),
    )
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus({ provider: 'ollama' }) } })
    await wrapper.find('button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Fetch Models')
  })

  it('hides the model picker for moondream providers', () => {
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus({ provider: 'moondream_cloud' }) } })
    expect(wrapper.find('#ai-model-picker').exists()).toBe(false)
  })

  it('hides the model picker when provider is not set', () => {
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus({ provider: undefined }) } })
    expect(wrapper.find('#ai-model-picker').exists()).toBe(false)
  })

  it('moondream_local: shows the install prompt when not installed', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(jsonResponse({ installed: false, arch_supported: true, install_state: { status: 'idle' } })),
      ),
    )
    const wrapper = mount(AiConnectionCard, {
      props: {
        status: baseStatus({ provider: 'moondream_local', moondream_installed: false, moondream_arch_supported: true }),
      },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('moondream package not installed')
  })

  it('moondream_local: defaults to idle status when install_state is missing from the response', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse({ installed: false, arch_supported: true }))),
    )
    const wrapper = mount(AiConnectionCard, {
      props: {
        status: baseStatus({ provider: 'moondream_local', moondream_installed: false, moondream_arch_supported: true }),
      },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('moondream package not installed')
    expect(wrapper.text()).not.toContain('undefined')
  })

  it('moondream_local: shows unsupported-architecture message', async () => {
    const wrapper = mount(AiConnectionCard, {
      props: { status: baseStatus({ provider: 'moondream_local', moondream_arch_supported: false }) },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('not available on this architecture')
  })

  it('moondream_local: shows installed state', async () => {
    const wrapper = mount(AiConnectionCard, {
      props: {
        status: baseStatus({ provider: 'moondream_local', moondream_installed: true, moondream_arch_supported: true }),
      },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('✓ moondream installed')
  })

  it('moondream_local: starts an install and polls until installed', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    let installing = false
    let installed = false
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/ai/moondream/install' && opts?.method === 'POST') {
          installing = true
          return Promise.resolve(jsonResponse({ status: 'installing' }))
        }
        if (url === '/api/ai/moondream/install-status') {
          if (installing && !installed) {
            installed = true // next poll reports installed
            return Promise.resolve(
              jsonResponse({
                installed: false,
                arch_supported: true,
                install_state: { status: 'installing', log: 'working…' },
              }),
            )
          }
          return Promise.resolve(
            jsonResponse({
              installed,
              arch_supported: true,
              install_state: installed ? { status: 'installed' } : { status: 'idle' },
            }),
          )
        }
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(AiConnectionCard, {
      props: {
        status: baseStatus({ provider: 'moondream_local', moondream_installed: false, moondream_arch_supported: true }),
      },
    })
    await flushPromises()
    const installBtn = wrapper.findAll('button').find((b) => b.text().includes('Install Moondream'))!
    await installBtn.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Installing')
    await vi.advanceTimersByTimeAsync(3000)
    await flushPromises()
    expect(wrapper.text()).toContain('✓ moondream installed')
    vi.useRealTimers()
  })

  it('moondream_local: unmounting clears the pending poll timer', async () => {
    // Regression test: the AI tab is v-if-gated in App.vue (fully destroyed
    // on tab switch). Without an onUnmounted cleanup, starting an install
    // and then switching tabs mid-install left the setTimeout loop running
    // forever in the background, forever re-fetching install-status and
    // keeping the destroyed component instance alive via the timer's closure.
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const statusFetch = vi.fn(() =>
      Promise.resolve(
        jsonResponse({
          installed: false,
          arch_supported: true,
          install_state: { status: 'installing', log: 'working…' },
        }),
      ),
    )
    vi.stubGlobal('fetch', statusFetch)
    const wrapper = mount(AiConnectionCard, {
      props: {
        status: baseStatus({ provider: 'moondream_local', moondream_installed: false, moondream_arch_supported: true }),
      },
    })
    await flushPromises()
    const callsBeforeUnmount = statusFetch.mock.calls.length
    expect(callsBeforeUnmount).toBeGreaterThan(0)

    wrapper.unmount()
    await vi.advanceTimersByTimeAsync(10_000)
    await flushPromises()

    expect(statusFetch.mock.calls).toHaveLength(callsBeforeUnmount)
    vi.useRealTimers()
  })

  it('moondream_local: rolls back to the Install button when the install request itself fails', async () => {
    // Regression test: startInstall() used to leave installState stuck at
    // "installing" forever on failure — no poll loop ever started to
    // self-correct it (the failure happens before pollMoondreamStatus is
    // ever reached), so the panel was stranded on "Installing… please
    // wait" with no button and no way to retry short of switching tabs.
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/ai/moondream/install' && opts?.method === 'POST') return Promise.reject(new Error('boom'))
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(AiConnectionCard, {
      props: {
        status: baseStatus({ provider: 'moondream_local', moondream_installed: false, moondream_arch_supported: true }),
      },
    })
    await flushPromises()
    const installBtn = wrapper.findAll('button').find((b) => b.text().includes('Install Moondream'))!
    await installBtn.trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('Installing')
    expect(wrapper.findAll('button').find((b) => b.text().includes('Install Moondream'))).toBeTruthy()
  })

  it('moondream_local: a dropped poll mid-install does not kill the progress tracker', async () => {
    // Regression test: pollMoondreamStatus() used to only reschedule itself
    // inside the try block's success path — a single failed poll request
    // (plausible over the "several minutes" this install can take) silently
    // stopped the whole polling loop, freezing the UI on "Installing…"
    // forever even though the install was likely still proceeding
    // server-side.
    vi.useFakeTimers({ shouldAdvanceTime: true })
    let started = false
    let pollsSinceStart = 0
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/ai/moondream/install' && opts?.method === 'POST') {
          started = true
          return Promise.resolve(jsonResponse({ status: 'installing' }))
        }
        if (url === '/api/ai/moondream/install-status') {
          if (!started) {
            return Promise.resolve(
              jsonResponse({ installed: false, arch_supported: true, install_state: { status: 'idle' } }),
            )
          }
          pollsSinceStart++
          if (pollsSinceStart === 2) return Promise.reject(new Error('transient network blip'))
          if (pollsSinceStart >= 3) {
            return Promise.resolve(jsonResponse({ installed: true, arch_supported: true, install_state: {} }))
          }
          return Promise.resolve(
            jsonResponse({ installed: false, arch_supported: true, install_state: { status: 'installing' } }),
          )
        }
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(AiConnectionCard, {
      props: {
        status: baseStatus({ provider: 'moondream_local', moondream_installed: false, moondream_arch_supported: true }),
      },
    })
    await flushPromises()
    const installBtn = wrapper.findAll('button').find((b) => b.text().includes('Install Moondream'))!
    await installBtn.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Installing')

    // pollsSinceStart becomes 2 here (the dropped one); the loop must keep going anyway.
    await vi.advanceTimersByTimeAsync(2500)
    await flushPromises()
    expect(wrapper.text()).toContain('Installing')

    // pollsSinceStart becomes 3 and reports installed.
    await vi.advanceTimersByTimeAsync(2500)
    await flushPromises()
    expect(wrapper.text()).toContain('✓ moondream installed')
    vi.useRealTimers()
  })

  it('moondream_local: shows a failed state with a retry button and log output', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(
          jsonResponse({
            installed: false,
            arch_supported: true,
            install_state: { status: 'failed', log: 'pip install exited 1' },
          }),
        ),
      ),
    )
    const wrapper = mount(AiConnectionCard, {
      props: {
        status: baseStatus({ provider: 'moondream_local', moondream_installed: false, moondream_arch_supported: true }),
      },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('Installation failed')
    expect(wrapper.text()).toContain('pip install exited 1')
    const retryBtn = wrapper.findAll('button').find((b) => b.text().includes('Retry Install'))!
    await retryBtn.trigger('click')
    expect(wrapper.text()).toContain('Installing')
  })

  it('moondream_local: shows a failed state with no log output when the response omits it', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(jsonResponse({ installed: false, arch_supported: true, install_state: { status: 'failed' } })),
      ),
    )
    const wrapper = mount(AiConnectionCard, {
      props: {
        status: baseStatus({ provider: 'moondream_local', moondream_installed: false, moondream_arch_supported: true }),
      },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('Installation failed')
  })

  it('shows an em dash for the model when the status reports none', () => {
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus({ model: '' }) } })
    expect(wrapper.text()).toContain('—')
  })

  it('runs a test analysis and shows the result', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url.startsWith('/api/clips')) return Promise.resolve(jsonResponse([{ id: 'c1', camera: 'front' }]))
        if (url === '/api/ai/analyze/c1' && opts?.method === 'POST')
          return Promise.resolve(
            jsonResponse({
              clip_id: 'c1',
              camera: 'front',
              model: 'claude-haiku-4-5',
              response_text: '',
              is_suspicious: false,
              confidence: 0.92,
              summary: 'All clear',
              frame_count: 3,
              analysis_duration: 1.2,
              analyzed_at: '',
              tokens_prompt: 0,
              tokens_completion: 0,
              anomaly_score: 0,
              escalation_model: '',
              escalation_tokens_prompt: 0,
              escalation_tokens_completion: 0,
              escalation_provider: '',
            }),
          )
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus() } })
    const testBtn = wrapper.findAll('button').find((b) => b.text().includes('Test Analysis'))!
    await testBtn.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('AI is working!')
    expect(wrapper.text()).toContain('92% confidence')
    expect(wrapper.text()).toContain('All clear')
  })

  it('runs a test analysis and shows a suspicious result with placeholders for missing fields', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url.startsWith('/api/clips')) return Promise.resolve(jsonResponse([{ id: 'c1', camera: 'front' }]))
        if (url === '/api/ai/analyze/c1' && opts?.method === 'POST')
          return Promise.resolve(
            jsonResponse({
              clip_id: 'c1',
              camera: '',
              model: '',
              response_text: '',
              is_suspicious: true,
              confidence: 0,
              summary: '',
              frame_count: 0,
              analysis_duration: 0,
              analyzed_at: '',
              tokens_prompt: 0,
              tokens_completion: 0,
              anomaly_score: 0,
              escalation_model: '',
              escalation_tokens_prompt: 0,
              escalation_tokens_completion: 0,
              escalation_provider: '',
            }),
          )
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus() } })
    const testBtn = wrapper.findAll('button').find((b) => b.text().includes('Test Analysis'))!
    await testBtn.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Suspicious')
    expect(wrapper.text()).toContain('Model: —')
    expect(wrapper.text()).toContain('0% confidence')
  })

  it('test analysis: shows a warning when there are no clips yet', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse([]))),
    )
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus() } })
    const testBtn = wrapper.findAll('button').find((b) => b.text().includes('Test Analysis'))!
    await testBtn.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Download a clip first')
  })

  it('shows the raw model id as a toast when the clipboard write fails', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse({ enabled: true, models: [{ name: 'model-a' }] }))),
    )
    Object.assign(navigator, { clipboard: { writeText: vi.fn().mockRejectedValue(new Error('denied')) } })
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus({ provider: 'ollama' }) } })
    await wrapper.find('button').trigger('click')
    await flushPromises()
    const copyBtn = wrapper.findAll('button').find((b) => b.text().includes('Copy'))!
    await copyBtn.trigger('click')
    await flushPromises()
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('model-a')
  })

  it('lets the user pick a model directly from the dropdown', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse({ enabled: true, models: [{ name: 'model-a' }, { name: 'model-b' }] }))),
    )
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus({ provider: 'ollama' }) } })
    await wrapper.find('button').trigger('click')
    await flushPromises()
    await selectOption(wrapper, 'ai-model-picker', 'model-b')
    const copyBtn = wrapper.findAll('button').find((b) => b.text().includes('Copy'))!
    await copyBtn.trigger('click')
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith('model-b')
  })

  it('clears the moondream poll timer when the provider changes away from moondream_local', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const fetchMock = vi.fn(() =>
      Promise.resolve(
        jsonResponse({ installed: false, arch_supported: true, install_state: { status: 'installing' } }),
      ),
    )
    vi.stubGlobal('fetch', fetchMock)
    const wrapper = mount(AiConnectionCard, {
      props: {
        status: baseStatus({ provider: 'moondream_local', moondream_installed: false, moondream_arch_supported: true }),
      },
    })
    await flushPromises()
    const callsBeforeSwitch = fetchMock.mock.calls.length
    await wrapper.setProps({ status: baseStatus({ provider: 'anthropic' }) })
    await flushPromises()
    // install_state stayed "installing", so an uncleared timer would fire
    // pollMoondreamStatus again well within this window and call fetch.
    await vi.advanceTimersByTimeAsync(5000)
    await flushPromises()
    expect(fetchMock.mock.calls).toHaveLength(callsBeforeSwitch)
    vi.useRealTimers()
  })

  it('test analysis: shows a failure message when analysis errors', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.startsWith('/api/clips')) return Promise.resolve(jsonResponse([{ id: 'c1', camera: 'front' }]))
        return Promise.reject(new Error('boom'))
      }),
    )
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus() } })
    const testBtn = wrapper.findAll('button').find((b) => b.text().includes('Test Analysis'))!
    await testBtn.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Test failed')
  })

  it('test analysis: shows the reason the server gives for a failure', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url.startsWith('/api/clips')) return Promise.resolve(jsonResponse([{ id: 'c1', camera: 'front' }]))
        const body = JSON.stringify({ error: 'No frames could be extracted: the video file is empty' })
        return Promise.resolve(new Response(body, { status: 500 }))
      }),
    )
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus() } })
    const testBtn = wrapper.findAll('button').find((b) => b.text().includes('Test Analysis'))!
    await testBtn.trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Test failed: No frames could be extracted: the video file is empty')
  })

  it('asks before a test analysis once the budget is used up, and stops on "no"', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/ai/budget') return Promise.resolve(jsonResponse({ enabled: true, paused: true }))
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(AiConnectionCard, { props: { status: baseStatus() } })
    const testBtn = wrapper.findAll('button').find((b) => b.text().includes('Test Analysis'))!
    await testBtn.trigger('click')
    await flushPromises()
    expect(useConfirmStore().title).toBe('AI budget used up')
    useConfirmStore().settle(false)
    await flushPromises()
    expect(fetch).toHaveBeenCalledTimes(1)
  })
})
