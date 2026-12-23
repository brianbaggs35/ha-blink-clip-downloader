import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import ClipAiPanel from './ClipAiPanel.vue'
import { useConfirmStore } from '../../stores/confirm'
import { usePromptOverlayStore } from '../../stores/promptOverlay'
import { useRefreshStore } from '../../stores/refresh'
import { useToastStore } from '../../stores/toast'

// PrimeVue's Select opens a teleported (to <body>) overlay on click and
// selects an option on click — see primevue/select's option template, and
// LibraryPage.spec.ts's identical helper.
async function selectFaceReportName(wrapper: ReturnType<typeof mount>, optionLabel: string) {
  await wrapper.find('#clip-ai-face-report-name .p-select-label').trigger('click')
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

const RESULT = {
  clip_id: 'c1',
  camera: 'front',
  model: 'claude-haiku-4-5',
  response_text: 'raw text',
  is_suspicious: true,
  confidence: 0.87,
  summary: 'Someone at the door',
  frame_count: 4,
  analysis_duration: 2,
  analyzed_at: '2026-01-05T10:00:00Z',
  tokens_prompt: 100,
  tokens_completion: 50,
  anomaly_score: 0.5,
  escalation_model: '',
  escalation_tokens_prompt: 0,
  escalation_tokens_completion: 0,
  escalation_provider: '',
  prompt_text: 'the actual prompt',
}

function mockFetch(routes: Record<string, unknown>) {
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, opts?: RequestInit) => {
      for (const [pattern, body] of Object.entries(routes)) {
        if (url.startsWith(pattern)) {
          if (typeof body === 'function')
            return Promise.resolve(jsonResponse((body as (o?: RequestInit) => unknown)(opts)))
          return Promise.resolve(jsonResponse(body))
        }
      }
      return Promise.reject(new Error(`unexpected fetch ${url}`))
    }),
  )
}

describe('ClipAiPanel', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('starts collapsed and fetches only the verdict until expanded', async () => {
    mockFetch({ '/api/ai/results/c1': null })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await flushPromises()
    expect(wrapper.find('.ai-panel-body').classes()).not.toContain('open')
    expect(vi.mocked(fetch).mock.calls.map((c) => c[0])).toEqual(['/api/ai/results/c1'])
  })

  describe('the verdict in the collapsed header', () => {
    it('flags a suspicious clip before the panel is opened', async () => {
      mockFetch({ '/api/ai/results/c1': RESULT })
      const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
      await flushPromises()
      const glyph = wrapper.find('[data-testid="ai-header-verdict"]')
      expect(glyph.find('[aria-hidden="true"]').text()).toBe('⚠')
      expect(glyph.find('.sr-only').text()).toBe('Flagged suspicious')
      expect(wrapper.find('.ai-panel-body').classes()).not.toContain('open')
    })

    it('marks a clear clip', async () => {
      mockFetch({ '/api/ai/results/c1': { ...RESULT, is_suspicious: false } })
      const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
      await flushPromises()
      const glyph = wrapper.find('[data-testid="ai-header-verdict"]')
      expect(glyph.find('[aria-hidden="true"]').text()).toBe('✓')
      expect(glyph.find('.sr-only').text()).toBe('Clear')
    })

    it('shows nothing for a clip with no analysis', async () => {
      mockFetch({ '/api/ai/results/c1': null })
      const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
      await flushPromises()
      expect(wrapper.find('[data-testid="ai-header-verdict"]').exists()).toBe(false)
    })

    it('stays plain when the verdict cannot be fetched, and opening the panel says what went wrong', async () => {
      vi.stubGlobal(
        'fetch',
        vi.fn(() => Promise.resolve(jsonResponse({ error: 'x' }, false))),
      )
      const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
      await flushPromises()
      expect(wrapper.find('[data-testid="ai-header-verdict"]').exists()).toBe(false)
      expect(wrapper.text()).not.toContain('Failed to load analysis')
      await wrapper.find('.ai-panel-hdr').trigger('click')
      await flushPromises()
      expect(wrapper.text()).toContain('Failed to load analysis')
    })

    it('does not overwrite a fuller load that has already started with a late, older answer', async () => {
      const results: ((value: Response) => void)[] = []
      vi.stubGlobal(
        'fetch',
        vi.fn((url: string) => {
          if (url.startsWith('/api/ai/results/')) return new Promise<Response>((resolve) => results.push(resolve))
          return Promise.resolve(jsonResponse(url.includes('/feedback/') ? null : { faces: [] }))
        }),
      )
      const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
      await wrapper.find('.ai-panel-hdr').trigger('click') // starts the full load while the verdict is still out
      expect(results).toHaveLength(2)

      results[1](jsonResponse({ ...RESULT, is_suspicious: false, summary: 'Newer' }))
      await flushPromises()
      results[0](jsonResponse({ ...RESULT, is_suspicious: true, summary: 'Older' }))
      await flushPromises()
      expect(wrapper.text()).toContain('Newer')
      expect(wrapper.text()).not.toContain('Older')
    })

    it('does not re-fetch the verdict for the same clip when the panel is opened', async () => {
      mockFetch({ '/api/ai/results/c1': RESULT, '/api/ai/feedback/c1': null, '/api/ai/faces': { faces: [] } })
      const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
      await flushPromises()
      expect(vi.mocked(fetch).mock.calls.filter((c) => c[0] === '/api/ai/results/c1')).toHaveLength(1)
      await wrapper.find('.ai-panel-hdr').trigger('click')
      await flushPromises()
      expect(wrapper.find('.ai-verdict').exists()).toBe(true)
    })
  })

  it('does not re-fetch when collapsed and re-expanded', async () => {
    mockFetch({ '/api/ai/results/c1': RESULT })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click') // expand: first load
    await flushPromises()
    expect(fetch).toHaveBeenCalledWith('/api/ai/results/c1', expect.anything())
    vi.mocked(fetch).mockClear()

    await wrapper.find('.ai-panel-hdr').trigger('click') // collapse
    await wrapper.find('.ai-panel-hdr').trigger('click') // re-expand: already loaded
    await flushPromises()
    expect(fetch).not.toHaveBeenCalled()
  })

  it('shows "Not analyzed yet" and an Analyze Now button when there is no result', async () => {
    mockFetch({ '/api/ai/results/c1': null })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Not analyzed yet')
    expect(wrapper.text()).toContain('Analyze Now')
  })

  it('renders a suspicious result with confidence, summary, and feedback prompt', async () => {
    mockFetch({ '/api/ai/results/c1': RESULT, '/api/ai/feedback/c1': null })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Suspicious')
    expect(wrapper.text()).toContain('87% confidence')
    expect(wrapper.text()).toContain('Someone at the door')
    expect(wrapper.text()).toContain('Was this verdict correct?')
  })

  it('shows a compact chip for each detected object label', async () => {
    mockFetch({
      '/api/ai/results/c1': {
        ...RESULT,
        detected_objects: [
          { label: 'person', count: 2, detections: 9, max_confidence: 0.91 },
          { label: 'zebra', count: 1, max_confidence: 0.8 },
        ],
      },
      '/api/ai/feedback/c1': null,
    })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    const chips = wrapper.findAll('.detection-chip')
    expect(chips).toHaveLength(2)
    // Named, not just a bare number — which said nothing about what was
    // counted, least of all behind the generic fallback emoji.
    expect(chips[0].text()).toContain('🧍')
    expect(chips[0].text()).toContain('2 people')
    // An unmapped label falls back to the generic box emoji instead of
    // silently dropping the chip, and stays singular at a count of one.
    expect(chips[1].text()).toContain('📦')
    expect(chips[1].text()).toContain('1 zebra')
  })

  it('explains what a detection count actually counts', async () => {
    // The number is the peak in any one frame, not the stored box total —
    // the chip has room for one of those, so the tooltip carries the rest.
    mockFetch({
      '/api/ai/results/c1': {
        ...RESULT,
        detected_objects: [{ label: 'car', count: 3, detections: 33, max_confidence: 0.94 }],
      },
      '/api/ai/feedback/c1': null,
    })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.find('.detection-chip').attributes('title')).toBe(
      '3 distinct cars tracked across the clip · 33 detection(s) over the sampled frames · up to 94% confidence',
    )
  })

  it('leaves out the box total for a result stored before it was recorded', async () => {
    mockFetch({
      '/api/ai/results/c1': {
        ...RESULT,
        detected_objects: [{ label: 'person', count: 1, max_confidence: 0.5 }],
      },
      '/api/ai/feedback/c1': null,
    })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.find('.detection-chip').attributes('title')).toBe(
      '1 distinct person tracked across the clip · up to 50% confidence',
    )
  })

  it('shows a chip for each sound the audio stage recognized', async () => {
    mockFetch({
      '/api/ai/results/c1': {
        ...RESULT,
        audio_labels: [
          { label: 'Shout', score: 0.61 },
          { label: 'Breaking glass, shatter', score: 0.44 },
          { label: 'Ratchet, pawl', score: 0.2 },
        ],
      },
      '/api/ai/feedback/c1': null,
    })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    const chips = wrapper.find('[data-testid="ai-audio"]').findAll('.detection-chip')
    expect(chips).toHaveLength(3)
    expect(chips[0].text()).toContain('🗣️')
    expect(chips[0].text()).toContain('Shout')
    // AudioSet names a class as a list of synonyms; the chip shows the
    // first and the tooltip keeps the rest.
    expect(chips[1].text()).toContain('💥')
    expect(chips[1].text()).toContain('Breaking glass')
    expect(chips[1].text()).not.toContain('shatter')
    expect(chips[1].attributes('title')).toContain('Breaking glass, shatter')
    // A class none of the keywords match still gets a chip rather than
    // silently disappearing.
    expect(chips[2].text()).toContain('🔊')
  })

  it('says on screen that the sounds are not a transcript', async () => {
    // The privacy promise has to be visible exactly where someone reads
    // "Speech" — not only in the docs and the option description.
    mockFetch({
      '/api/ai/results/c1': { ...RESULT, audio_labels: [{ label: 'Speech', score: 0.9 }] },
      '/api/ai/feedback/c1': null,
    })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    const audio = wrapper.find('[data-testid="ai-audio"]')
    expect(audio.text()).toContain('never transcribed')
    expect(audio.find('.detection-chip').attributes('title')).toBe(
      "Speech · 90% confidence · a sound classifier's guess, not a transcript",
    )
  })

  // Every one of these sections belongs to an optional stage that is off
  // by default, so the panel on an ordinary result must show none of
  // them. One test, because it was the same test three times with a
  // different selector.
  it.each([
    ['the audio chips', '[data-testid="ai-audio"]'],
    ['the security assessment', '[data-testid="ai-security"]'],
    ['the detection chips', '.detection-chip'],
  ])('renders none of %s when the stage produced nothing', async (_what, selector) => {
    mockFetch({ '/api/ai/results/c1': RESULT, '/api/ai/feedback/c1': null })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.find(selector).exists()).toBe(false)
  })

  it('shows the security assessment when the security layer found something', async () => {
    mockFetch({
      '/api/ai/results/c1': {
        ...RESULT,
        risk_score: 82.4,
        severity: 'critical',
        evidence_quality: 0.58,
        security_events: [
          {
            id: 1,
            clip_id: 'c1',
            camera: 'front',
            event_type: 'subject_present',
            severity: 'routine',
            confidence: 0.9,
            risk_score: 82.4,
            evidence_quality: 0.58,
            detail: 'A person was visible for at least 10s.',
            subject_label: 'person',
            track_id: 1,
            asset_name: '',
            asset_type: '',
            start_offset: 0,
            end_offset: 10,
            evidence: {},
            created_at: '2026-01-05T10:00:00Z',
          },
          {
            id: 2,
            clip_id: 'c1',
            camera: 'front',
            event_type: 'impact_candidate',
            severity: 'critical',
            confidence: 0.8,
            risk_score: 82.4,
            evidence_quality: 0.58,
            detail: 'Possible impact with the blue sedan.',
            subject_label: 'person',
            track_id: 1,
            asset_name: 'blue sedan',
            asset_type: 'vehicle',
            start_offset: 6,
            end_offset: 10,
            evidence: {},
            created_at: '2026-01-05T10:00:00Z',
          },
          {
            id: 3,
            clip_id: 'c1',
            camera: 'front',
            event_type: 'multiple_subjects',
            severity: 'routine',
            confidence: 0.7,
            risk_score: 82.4,
            evidence_quality: 0.58,
            detail: '2 separate people were tracked in this clip.',
            subject_label: 'person',
            track_id: null,
            asset_name: '',
            asset_type: '',
            start_offset: 4,
            end_offset: 8,
            evidence: {},
            created_at: '2026-01-05T10:00:00Z',
          },
        ],
      },
      '/api/ai/feedback/c1': null,
    })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    const panel = wrapper.find('[data-testid="ai-security"]')
    expect(panel.exists()).toBe(true)
    expect(panel.text()).toContain('Critical · risk 82')
    expect(panel.text()).toContain('58% moderate')
    // Most severe first — a list led by "a person was visible" buries the
    // reason the clip matters — then earliest within a severity.
    const rows = panel.findAll('.ai-security-list li')
    expect(rows[0].text()).toContain('Impact candidate')
    expect(rows[0].text()).toContain('0:06')
    expect(rows[1].text()).toContain('Subject present')
    expect(rows[2].text()).toContain('Multiple subjects')
  })

  it('says when the flag came from detection evidence rather than the model', async () => {
    mockFetch({
      '/api/ai/results/c1': {
        ...RESULT,
        risk_override_applied: true,
        risk_score: 88,
        severity: 'critical',
        evidence_quality: 0.7,
        security_events: [
          {
            id: 1,
            clip_id: 'c1',
            camera: 'front',
            event_type: 'impact_candidate',
            severity: 'critical',
            confidence: 0.8,
            risk_score: 88,
            evidence_quality: 0.7,
            detail: 'Possible impact with the blue sedan.',
            subject_label: 'person',
            track_id: 1,
            asset_name: 'blue sedan',
            asset_type: 'vehicle',
            start_offset: 6,
            end_offset: 10,
            evidence: {},
            created_at: '2026-01-05T10:00:00Z',
          },
        ],
      },
      '/api/ai/feedback/c1': null,
    })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('the AI model itself reported nothing unusual')
  })

  it('says when a flag was cleared because the clip was a routine trip through a door', async () => {
    const event = {
      id: 1,
      clip_id: 'c1',
      camera: 'front',
      event_type: 'door_used',
      severity: 'routine' as const,
      confidence: 0.8,
      risk_score: 22,
      evidence_quality: 0.7,
      detail: 'The person was at "Front door" for under 5s and was then not seen again for the rest of the clip.',
      subject_label: 'person',
      track_id: 1,
      asset_name: 'Front door',
      asset_type: 'door',
      start_offset: 3,
      end_offset: 5,
      evidence: {},
      created_at: '2026-01-05T10:00:00Z',
    }
    mockFetch({
      '/api/ai/results/c1': {
        ...RESULT,
        is_suspicious: false,
        routine_visit_applied: true,
        risk_score: 22,
        severity: 'routine',
        evidence_quality: 0.7,
        security_events: [event],
      },
      '/api/ai/feedback/c1': null,
    })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    const note = wrapper.find('[data-testid="ai-routine-visit"]')
    expect(note.exists()).toBe(true)
    expect(note.text()).toContain('Cleared as routine door use')
    expect(wrapper.find('.ai-security-list').text()).toContain('Door used')
  })

  it('says nothing about routine door use on an ordinary clip', async () => {
    mockFetch({
      '/api/ai/results/c1': {
        ...RESULT,
        risk_score: 12,
        severity: 'routine',
        evidence_quality: 0.7,
        security_events: [
          {
            id: 1,
            clip_id: 'c1',
            camera: 'front',
            event_type: 'subject_present',
            severity: 'routine',
            confidence: 0.8,
            risk_score: 12,
            evidence_quality: 0.7,
            detail: 'A person was visible.',
            subject_label: 'person',
            track_id: 1,
            asset_name: '',
            asset_type: '',
            start_offset: 0,
            end_offset: 2,
            evidence: {},
            created_at: '2026-01-05T10:00:00Z',
          },
        ],
      },
      '/api/ai/feedback/c1': null,
    })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="ai-security"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="ai-routine-visit"]').exists()).toBe(false)
  })

  it('says why face recognition did or did not count a clip', async () => {
    mockFetch({
      '/api/ai/results/c1': {
        ...RESULT,
        face_outcome: 'no_faces',
        faces_seen: 0,
        faces_matched: 0,
        faces_unclear: 0,
      },
      '/api/ai/feedback/c1': null,
    })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="ai-face-outcome"]').text()).toContain('No face was found')
  })

  it('says nothing about faces for an analysis recognition never examined', async () => {
    mockFetch({
      '/api/ai/results/c1': { ...RESULT, face_outcome: '' },
      '/api/ai/feedback/c1': null,
    })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="ai-face-outcome"]').exists()).toBe(false)
  })

  it('renders safely when an older analysis row has events but no scores', async () => {
    mockFetch({
      '/api/ai/results/c1': {
        ...RESULT,
        security_events: [
          {
            id: 1,
            clip_id: 'c1',
            camera: 'front',
            event_type: 'zone_entered',
            severity: 'noteworthy',
            confidence: 0.8,
            risk_score: 0,
            evidence_quality: 0,
            detail: 'Crossed into the marked area.',
            subject_label: 'person',
            track_id: 1,
            asset_name: '',
            asset_type: '',
            start_offset: 2,
            end_offset: 4,
            evidence: {},
            created_at: '2026-01-05T10:00:00Z',
          },
        ],
      },
      '/api/ai/feedback/c1': null,
    })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    const panel = wrapper.find('[data-testid="ai-security"]')
    expect(panel.text()).toContain('Routine · risk 0')
    expect(panel.text()).toContain('0% weak')
  })

  it('shows existing feedback verdict instead of the prompt buttons', async () => {
    mockFetch({
      '/api/ai/results/c1': RESULT,
      '/api/ai/feedback/c1': {
        id: 1,
        clip_id: 'c1',
        camera: 'front',
        analysis_result_id: 1,
        original_suspicious: true,
        original_confidence: 0.87,
        correct: false,
        correction_note: 'false alarm',
        corrected_suspicious: false,
        created_at: '',
        trained_at: '',
      },
    })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Marked incorrect')
    expect(wrapper.text()).toContain('false alarm')
  })

  it('toggles the raw response block', async () => {
    mockFetch({ '/api/ai/results/c1': RESULT, '/api/ai/feedback/c1': null })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('raw text')
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Full response'))!
      .trigger('click')
    expect(wrapper.text()).toContain('raw text')
  })

  it('only shows the Prompt button when promptDebugEnabled is true', async () => {
    mockFetch({ '/api/ai/results/c1': RESULT, '/api/ai/feedback/c1': null })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1', promptDebugEnabled: true } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    const promptBtn = wrapper.findAll('button').find((b) => b.text().includes('Prompt'))
    expect(promptBtn).toBeTruthy()
    await promptBtn!.trigger('click')
    expect(usePromptOverlayStore().promptText).toBe('the actual prompt')
  })

  it('shows an empty prompt overlay for a clip analyzed before prompt debug was ever recorded', async () => {
    mockFetch({ '/api/ai/results/c1': { ...RESULT, prompt_text: undefined }, '/api/ai/feedback/c1': null })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1', promptDebugEnabled: true } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    const promptBtn = wrapper.findAll('button').find((b) => b.text().includes('Prompt'))
    await promptBtn!.trigger('click')
    expect(usePromptOverlayStore().promptText).toBe('')
  })

  it('shows 0% (not blank) confidence for a zero-confidence result', async () => {
    mockFetch({ '/api/ai/results/c1': { ...RESULT, confidence: 0 }, '/api/ai/feedback/c1': null })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('0% confidence')
  })

  it('re-analyzes and reloads the result', async () => {
    let analyzed = false
    mockFetch({
      '/api/ai/analyze/c1': () => {
        analyzed = true
        return RESULT
      },
      '/api/ai/results/c1': () => (analyzed ? RESULT : null),
      '/api/ai/feedback/c1': null,
    })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Not analyzed yet')
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Analyze Now'))!
      .trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('87% confidence')
  })

  it('shows a load error when fetching the result fails', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new Error('network down'))),
    )
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Failed to load analysis')
  })

  it('shows a toast and lets the user retry when analyze fails on a never-analyzed clip', async () => {
    // Regression test: analyzeNow()'s catch used to set loadError, which
    // permanently stranded the panel on "Failed to load analysis" — loaded
    // stays true from the earlier successful (empty) load, so toggle()'s
    // `!loaded.value` guard never re-fetches, and there was no way back to
    // the retry button short of remounting the whole component.
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/ai/analyze/c1') return Promise.reject(new Error('boom'))
        if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(null))
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Analyze Now'))!
      .trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('Failed to load analysis')
    expect(wrapper.text()).toContain('Not analyzed yet')
    expect(wrapper.findAll('button').find((b) => b.text().includes('Analyze Now'))).toBeTruthy()
  })

  it('says why the server could not analyze the clip', async () => {
    const reason = 'No frames could be extracted: the video file is empty'
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/ai/analyze/c1')
          return Promise.resolve(new Response(JSON.stringify({ error: reason }), { status: 500 }))
        return Promise.resolve(jsonResponse(null))
      }),
    )
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Analyze Now'))!
      .trigger('click')
    await flushPromises()
    expect(useToastStore().message).toBe(`Analysis failed: ${reason}`)
    expect(useToastStore().isError).toBe(true)
    expect(wrapper.text()).toContain('Not analyzed yet')
  })

  it('keeps showing the existing result if a re-analyze attempt fails', async () => {
    // Regression test: a transient re-analyze failure must not hide the
    // still-valid previous result behind a blanket "Failed to load
    // analysis" message — nothing changed server-side, so the old result
    // is still accurate.
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/ai/analyze/c1') return Promise.reject(new Error('boom'))
        if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(RESULT))
        if (url === '/api/ai/feedback/c1') return Promise.resolve(jsonResponse(null))
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('87% confidence')

    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Re-analyze'))!
      .trigger('click')
    await flushPromises()

    expect(wrapper.text()).not.toContain('Failed to load analysis')
    expect(wrapper.text()).toContain('87% confidence')
  })

  it('shows the result even when the feedback fetch itself fails', async () => {
    // getFeedbackForClip() is deliberately best-effort (.catch(() => null))
    // — a broken/500ing feedback lookup must not block the analysis result
    // itself from rendering.
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(RESULT))
        if (url === '/api/ai/feedback/c1') return Promise.resolve(jsonResponse(null, false))
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('87% confidence')
  })

  it('renders a clean (non-suspicious) result without summary/analyzed_at/frame_count', async () => {
    const clean = { ...RESULT, is_suspicious: false, summary: '', analyzed_at: '', frame_count: 0 }
    mockFetch({ '/api/ai/results/c1': clean, '/api/ai/feedback/c1': null })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.find('.ai-badge-clean').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('frame(s) analyzed')
  })

  it('shows the "Marked correct" verdict when feedback.correct is true', async () => {
    mockFetch({
      '/api/ai/results/c1': RESULT,
      '/api/ai/feedback/c1': {
        id: 1,
        clip_id: 'c1',
        camera: 'front',
        analysis_result_id: 1,
        original_suspicious: true,
        original_confidence: 0.87,
        correct: true,
        correction_note: '',
        corrected_suspicious: null,
        created_at: '',
        trained_at: '',
      },
    })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Marked correct')
  })

  it('"Change" clears feedback and shows the quick-feedback prompt again', async () => {
    mockFetch({
      '/api/ai/results/c1': RESULT,
      '/api/ai/feedback/c1': {
        id: 1,
        clip_id: 'c1',
        camera: 'front',
        analysis_result_id: 1,
        original_suspicious: true,
        original_confidence: 0.87,
        correct: true,
        correction_note: '',
        corrected_suspicious: null,
        created_at: '',
        trained_at: '',
      },
    })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Change')!
      .trigger('click')
    expect(wrapper.text()).toContain('Was this verdict correct?')
  })

  it('"Clear" deletes the stored feedback, bumps refresh, and shows the quick-feedback prompt again', async () => {
    let deleteCalled = false
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/ai/feedback/c1' && opts?.method === 'DELETE') {
          deleteCalled = true
          return Promise.resolve(jsonResponse({ deleted: true }))
        }
        if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(RESULT))
        if (url === '/api/ai/feedback/c1') {
          return Promise.resolve(
            jsonResponse({
              id: 1,
              clip_id: 'c1',
              camera: 'front',
              analysis_result_id: 1,
              original_suspicious: true,
              original_confidence: 0.87,
              correct: true,
              correction_note: '',
              corrected_suspicious: null,
              created_at: '',
              trained_at: '',
            }),
          )
        }
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    const tickBefore = useRefreshStore().tick
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Marked correct')
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Clear')!
      .trigger('click')
    await flushPromises()
    expect(deleteCalled).toBe(true)
    expect(wrapper.text()).toContain('Was this verdict correct?')
    expect(useToastStore().message).toBe('Feedback cleared')
    expect(useRefreshStore().tick).toBeGreaterThan(tickBefore)
  })

  it('shows a toast and keeps the existing feedback when clearing fails', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/ai/feedback/c1' && opts?.method === 'DELETE') return Promise.reject(new Error('down'))
        if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(RESULT))
        if (url === '/api/ai/feedback/c1') {
          return Promise.resolve(
            jsonResponse({
              id: 1,
              clip_id: 'c1',
              camera: 'front',
              analysis_result_id: 1,
              original_suspicious: true,
              original_confidence: 0.87,
              correct: true,
              correction_note: '',
              corrected_suspicious: null,
              created_at: '',
              trained_at: '',
            }),
          )
        }
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Clear')!
      .trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Marked correct')
    expect(useToastStore().message).toBe('Failed to clear feedback')
    expect(useToastStore().isError).toBe(true)
  })

  it('opens the note form on "Incorrect" with a checkbox proposing the opposite verdict, and submits it', async () => {
    // RESULT.is_suspicious is true, so the one valid correction is "should
    // NOT have been flagged suspicious" — checking the box must send
    // corrected_suspicious: false here, not true (regression test for the
    // bug where the checkbox always proposed "suspicious" regardless of
    // the clip's current verdict).
    let submittedBody: unknown
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/ai/feedback/c1' && opts?.method === 'POST') {
          submittedBody = JSON.parse(opts.body as string)
          return Promise.resolve(jsonResponse({ saved: true }))
        }
        if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(RESULT))
        if (url === '/api/ai/feedback/c1') return Promise.resolve(jsonResponse(null))
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('👎 Incorrect'))!
      .trigger('click')
    expect(wrapper.find('input.tag-input').exists()).toBe(true)
    expect(wrapper.text()).toContain('Should not have been flagged suspicious')
    expect(wrapper.text()).not.toContain('Should have been flagged suspicious instead')
    await wrapper.find('input.tag-input').setValue('it was just the mail carrier')
    await wrapper.find('input[type="checkbox"]').setValue(true)
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Submit')!
      .trigger('click')
    await flushPromises()
    expect(submittedBody).toEqual({
      correct: false,
      correction_note: 'it was just the mail carrier',
      corrected_suspicious: false,
    })
  })

  it('proposes "should have been flagged suspicious instead" when the clip is currently clear', async () => {
    const clean = { ...RESULT, is_suspicious: false }
    let submittedBody: unknown
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/ai/feedback/c1' && opts?.method === 'POST') {
          submittedBody = JSON.parse(opts.body as string)
          return Promise.resolve(jsonResponse({ saved: true }))
        }
        if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(clean))
        if (url === '/api/ai/feedback/c1') return Promise.resolve(jsonResponse(null))
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('👎 Incorrect'))!
      .trigger('click')
    expect(wrapper.text()).toContain('Should have been flagged suspicious instead')
    expect(wrapper.text()).not.toContain('Should not have been flagged suspicious')
    await wrapper.find('input[type="checkbox"]').setValue(true)
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Submit')!
      .trigger('click')
    await flushPromises()
    expect(submittedBody).toEqual({
      correct: false,
      correction_note: '',
      corrected_suspicious: true,
    })
  })

  it('treats a null is_suspicious (legacy row predating the column default) as not-suspicious when proposing a correction', async () => {
    // is_suspicious is nullable in the DB schema (no NOT NULL constraint) --
    // a pre-existing row could come back with null rather than a real
    // boolean. The proposed correction must fall back the same way an
    // explicit `false` does, not propagate null into the request body.
    const legacyRow = { ...RESULT, is_suspicious: null }
    let submittedBody: unknown
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/ai/feedback/c1' && opts?.method === 'POST') {
          submittedBody = JSON.parse(opts.body as string)
          return Promise.resolve(jsonResponse({ saved: true }))
        }
        if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(legacyRow))
        if (url === '/api/ai/feedback/c1') return Promise.resolve(jsonResponse(null))
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('👎 Incorrect'))!
      .trigger('click')
    await wrapper.find('input[type="checkbox"]').setValue(true)
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Submit')!
      .trigger('click')
    await flushPromises()
    expect(submittedBody).toEqual({
      correct: false,
      correction_note: '',
      corrected_suspicious: true,
    })
  })

  it('submits the feedback note without checking corrected-suspicious', async () => {
    let submittedBody: unknown
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/ai/feedback/c1' && opts?.method === 'POST') {
          submittedBody = JSON.parse(opts.body as string)
          return Promise.resolve(jsonResponse({ saved: true }))
        }
        if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(RESULT))
        if (url === '/api/ai/feedback/c1') return Promise.resolve(jsonResponse(null))
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('👎 Incorrect'))!
      .trigger('click')
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Submit')!
      .trigger('click')
    await flushPromises()
    expect(submittedBody).toEqual({ correct: false, correction_note: '', corrected_suspicious: undefined })
  })

  it('keeps the feedback note form open and shows a toast when submitting it fails', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/ai/feedback/c1' && opts?.method === 'POST') return Promise.reject(new Error('down'))
        if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(RESULT))
        if (url === '/api/ai/feedback/c1') return Promise.resolve(jsonResponse(null))
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('👎 Incorrect'))!
      .trigger('click')
    await wrapper.find('input.tag-input').setValue('it was just the mail carrier')
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Submit')!
      .trigger('click')
    await flushPromises()
    expect(useToastStore().message).toBe('Failed to save feedback')
    expect(useToastStore().isError).toBe(true)
    expect(wrapper.find('input.tag-input').exists()).toBe(true)
    expect((wrapper.find('input.tag-input').element as HTMLInputElement).value).toBe('it was just the mail carrier')
  })

  it('falls back to placeholders when model and response text are missing', async () => {
    mockFetch({ '/api/ai/results/c1': { ...RESULT, model: '', response_text: '' }, '/api/ai/feedback/c1': null })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Model: —')
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('Full response'))!
      .trigger('click')
    expect(wrapper.text()).toContain('📄 Hide response')
  })

  it('cancels the feedback note form', async () => {
    mockFetch({ '/api/ai/results/c1': RESULT, '/api/ai/feedback/c1': null })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('👎 Incorrect'))!
      .trigger('click')
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Cancel')!
      .trigger('click')
    expect(wrapper.find('input.tag-input').exists()).toBe(false)
  })

  it('shows a toast and keeps the prompt when feedback submission fails', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/ai/feedback/c1' && opts?.method === 'POST') return Promise.reject(new Error('down'))
        if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(RESULT))
        if (url === '/api/ai/feedback/c1') return Promise.resolve(jsonResponse(null))
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('👍 Correct'))!
      .trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('Was this verdict correct?')
  })

  it('submits quick "correct" feedback and reloads', async () => {
    mockFetch({
      '/api/ai/results/c1': RESULT,
      '/api/ai/feedback/c1': null,
      '/api/ai/feedback/c1|POST': { saved: true },
    })
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/ai/feedback/c1' && opts?.method === 'POST')
          return Promise.resolve(jsonResponse({ saved: true }))
        if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(RESULT))
        if (url === '/api/ai/feedback/c1') return Promise.resolve(jsonResponse(null))
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('👍 Correct'))!
      .trigger('click')
    await flushPromises()
    expect(vi.mocked(fetch)).toHaveBeenCalledWith('/api/ai/feedback/c1', expect.objectContaining({ method: 'POST' }))
  })

  it('bumps the shared refresh store on a successful feedback submission', async () => {
    // Regression test: this panel can be opened (via the clip modal) from
    // the AI tab's Suspicious Activity Feed without switching tabs — without
    // this, AdaptiveLearningCard's accuracy stats and SuspiciousFeed's own
    // list had no way to learn that feedback changed and stayed stale.
    mockFetch({
      '/api/ai/results/c1': RESULT,
      '/api/ai/feedback/c1': null,
      '/api/ai/feedback/c1|POST': { saved: true },
    })
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, opts?: RequestInit) => {
        if (url === '/api/ai/feedback/c1' && opts?.method === 'POST')
          return Promise.resolve(jsonResponse({ saved: true }))
        if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(RESULT))
        if (url === '/api/ai/feedback/c1') return Promise.resolve(jsonResponse(null))
        return Promise.reject(new Error(`unexpected ${url}`))
      }),
    )
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    const tickBefore = useRefreshStore().tick
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('👍 Correct'))!
      .trigger('click')
    await flushPromises()
    expect(useRefreshStore().tick).toBeGreaterThan(tickBefore)
  })

  describe('a closed panel', () => {
    // Closing only clips the body from view; `inert` is what keeps its buttons
    // from being pressed (e2e/clip-ai-panel-sparse.spec.ts proves it in a browser).
    it('keeps its body inert until it is opened, and again once closed', async () => {
      mockFetch({ '/api/ai/results/c1': RESULT, '/api/ai/feedback/c1': null, '/api/ai/faces': { faces: [] } })
      const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
      await flushPromises()
      const body = wrapper.find('.ai-panel-body')
      expect(body.attributes('inert')).toBeDefined()
      await wrapper.find('.ai-panel-hdr').trigger('click')
      await flushPromises()
      expect(body.attributes('inert')).toBeUndefined()
      await wrapper.find('.ai-panel-hdr').trigger('click')
      expect(body.attributes('inert')).toBeDefined()
    })

    it('offers no face report while the enrolled names are still being read', async () => {
      let answerNames!: (value: Response) => void
      vi.stubGlobal(
        'fetch',
        vi.fn((url: string) => {
          if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(RESULT))
          if (url === '/api/ai/feedback/c1') return Promise.resolve(jsonResponse(null))
          if (url === '/api/ai/faces') return new Promise<Response>((resolve) => (answerNames = resolve))
          return Promise.reject(new Error(`unexpected ${url}`))
        }),
      )
      const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
      await flushPromises()
      await wrapper.find('.ai-panel-hdr').trigger('click')
      await flushPromises()
      expect(wrapper.text()).toContain('Loading')
      expect(wrapper.text()).not.toContain('Wrong match')
      answerNames(jsonResponse({ faces: [] }))
      await flushPromises()
      expect(wrapper.text()).toContain('Wrong match')
    })
  })

  describe('face recognition feedback', () => {
    it('offers both "Report a missed face match" and "Wrong match" when no bypass applied on this clip', async () => {
      mockFetch({ '/api/ai/results/c1': RESULT, '/api/ai/feedback/c1': null })
      const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
      await wrapper.find('.ai-panel-hdr').trigger('click')
      await flushPromises()
      expect(wrapper.text()).toContain('Report a missed face match')
      expect(wrapper.text()).toContain('Wrong match')
    })

    it('offers "Wrong match" instead, naming the recognized person, when a bypass applied', async () => {
      const bypassed = { ...RESULT, face_bypass_applied: true, face_bypass_names: 'Brian' }
      mockFetch({ '/api/ai/results/c1': bypassed, '/api/ai/feedback/c1': null })
      const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
      await wrapper.find('.ai-panel-hdr').trigger('click')
      await flushPromises()
      expect(wrapper.text()).toContain('Face match (Brian)')
      expect(wrapper.text()).toContain('Wrong match')
      expect(wrapper.text()).not.toContain('Report a missed face match')
    })

    it('submits a false_negative report with no person_name when nobody is enrolled', async () => {
      let posted: unknown
      vi.stubGlobal(
        'fetch',
        vi.fn((url: string, opts?: RequestInit) => {
          if (url === '/api/ai/faces/feedback/c1' && opts?.method === 'POST') {
            posted = JSON.parse(opts.body as string)
            return Promise.resolve(jsonResponse({ saved: true }))
          }
          if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(RESULT))
          if (url === '/api/ai/feedback/c1') return Promise.resolve(jsonResponse(null))
          if (url === '/api/ai/faces') return Promise.resolve(jsonResponse({ available: true, faces: [] }))
          return Promise.reject(new Error(`unexpected ${url}`))
        }),
      )
      const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
      await wrapper.find('.ai-panel-hdr').trigger('click')
      await flushPromises()
      await wrapper
        .findAll('button')
        .find((b) => b.text().includes('Report a missed face match'))!
        .trigger('click')
      await flushPromises()
      expect(posted).toEqual({ report_type: 'false_negative', note: '', person_name: '' })
      expect(wrapper.text()).toContain('Reported')
      // The report button is replaced by the confirmation, not left clickable.
      expect(wrapper.text()).not.toContain('Report a missed face match')
    })

    it('auto-attaches the sole enrolled name when reporting a missed match with only one person on file', async () => {
      let posted: unknown
      vi.stubGlobal(
        'fetch',
        vi.fn((url: string, opts?: RequestInit) => {
          if (url === '/api/ai/faces/feedback/c1' && opts?.method === 'POST') {
            posted = JSON.parse(opts.body as string)
            return Promise.resolve(jsonResponse({ saved: true }))
          }
          if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(RESULT))
          if (url === '/api/ai/feedback/c1') return Promise.resolve(jsonResponse(null))
          if (url === '/api/ai/faces')
            return Promise.resolve(
              jsonResponse({ available: true, faces: [{ id: 1, name: 'Brian', created_at: '', approved: true }] }),
            )
          return Promise.reject(new Error(`unexpected ${url}`))
        }),
      )
      const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
      await wrapper.find('.ai-panel-hdr').trigger('click')
      await flushPromises()
      await wrapper
        .findAll('button')
        .find((b) => b.text().includes('Report a missed face match'))!
        .trigger('click')
      await flushPromises()
      expect(posted).toEqual({ report_type: 'false_negative', note: '', person_name: 'Brian' })
      expect(wrapper.text()).toContain('Reported')
    })

    it('lets the reporter pick who was missed when more than one person is enrolled', async () => {
      let posted: unknown
      vi.stubGlobal(
        'fetch',
        vi.fn((url: string, opts?: RequestInit) => {
          if (url === '/api/ai/faces/feedback/c1' && opts?.method === 'POST') {
            posted = JSON.parse(opts.body as string)
            return Promise.resolve(jsonResponse({ saved: true }))
          }
          if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(RESULT))
          if (url === '/api/ai/feedback/c1') return Promise.resolve(jsonResponse(null))
          if (url === '/api/ai/faces')
            return Promise.resolve(
              jsonResponse({
                available: true,
                faces: [
                  { id: 1, name: 'Brian', created_at: '', approved: true },
                  { id: 2, name: 'Casey', created_at: '', approved: true },
                ],
              }),
            )
          return Promise.reject(new Error(`unexpected ${url}`))
        }),
      )
      const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
      await wrapper.find('.ai-panel-hdr').trigger('click')
      await flushPromises()
      await wrapper
        .findAll('button')
        .find((b) => b.text().includes('Report a missed face match'))!
        .trigger('click')
      await flushPromises()
      // Not submitted yet — a picker with both names should be showing instead.
      expect(posted).toBeUndefined()
      expect(wrapper.find('#clip-ai-face-report-name').exists()).toBe(true)
      await wrapper.find('#clip-ai-face-report-name .p-select-label').trigger('click')
      await flushPromises()
      const optionLabels = [...document.body.querySelectorAll('[role="option"]')].map((el) =>
        el.getAttribute('aria-label'),
      )
      expect(optionLabels).toContain('Brian')
      expect(optionLabels).toContain('Casey')
      const casey = [...document.body.querySelectorAll('[role="option"]')].find(
        (el) => el.getAttribute('aria-label') === 'Casey',
      ) as HTMLElement
      await new DOMWrapper(casey).trigger('click')
      await flushPromises()
      await wrapper
        .findAll('button')
        .find((b) => b.text().includes('Submit report'))!
        .trigger('click')
      await flushPromises()
      expect(posted).toEqual({ report_type: 'false_negative', note: '', person_name: 'Casey' })
      expect(wrapper.text()).toContain('Reported')
    })

    it('submits a false_positive report from the non-bypass "Wrong match" button when nobody is enrolled', async () => {
      let posted: unknown
      vi.stubGlobal(
        'fetch',
        vi.fn((url: string, opts?: RequestInit) => {
          if (url === '/api/ai/faces/feedback/c1' && opts?.method === 'POST') {
            posted = JSON.parse(opts.body as string)
            return Promise.resolve(jsonResponse({ saved: true }))
          }
          if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(RESULT))
          if (url === '/api/ai/feedback/c1') return Promise.resolve(jsonResponse(null))
          if (url === '/api/ai/faces') return Promise.resolve(jsonResponse({ available: true, faces: [] }))
          return Promise.reject(new Error(`unexpected ${url}`))
        }),
      )
      const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
      await wrapper.find('.ai-panel-hdr').trigger('click')
      await flushPromises()
      await wrapper
        .findAll('button')
        .find((b) => b.text().includes('Wrong match'))!
        .trigger('click')
      await flushPromises()
      expect(posted).toEqual({ report_type: 'false_positive', note: '', person_name: '' })
      expect(wrapper.text()).toContain('Reported')
    })

    it('lets the reporter pick who was wrongly matched when more than one person is enrolled', async () => {
      let posted: unknown
      vi.stubGlobal(
        'fetch',
        vi.fn((url: string, opts?: RequestInit) => {
          if (url === '/api/ai/faces/feedback/c1' && opts?.method === 'POST') {
            posted = JSON.parse(opts.body as string)
            return Promise.resolve(jsonResponse({ saved: true }))
          }
          if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(RESULT))
          if (url === '/api/ai/feedback/c1') return Promise.resolve(jsonResponse(null))
          if (url === '/api/ai/faces')
            return Promise.resolve(
              jsonResponse({
                available: true,
                faces: [
                  { id: 1, name: 'Brian', created_at: '', approved: true },
                  { id: 2, name: 'Casey', created_at: '', approved: true },
                ],
              }),
            )
          return Promise.reject(new Error(`unexpected ${url}`))
        }),
      )
      const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
      await wrapper.find('.ai-panel-hdr').trigger('click')
      await flushPromises()
      await wrapper
        .findAll('button')
        .find((b) => b.text().includes('Wrong match'))!
        .trigger('click')
      await flushPromises()
      // Not submitted yet — a picker with both names should be showing instead.
      expect(posted).toBeUndefined()
      expect(wrapper.text()).toContain('Who was wrongly matched?')
      expect(wrapper.find('#clip-ai-face-report-name').exists()).toBe(true)
      await selectFaceReportName(wrapper, 'Casey')
      await wrapper
        .findAll('button')
        .find((b) => b.text().includes('Submit report'))!
        .trigger('click')
      await flushPromises()
      expect(posted).toEqual({ report_type: 'false_positive', note: '', person_name: 'Casey' })
      expect(wrapper.text()).toContain('Reported')
    })

    it('cancels the missed-match person picker without submitting', async () => {
      mockFetch({
        '/api/ai/results/c1': RESULT,
        '/api/ai/feedback/c1': null,
        '/api/ai/faces': {
          available: true,
          faces: [
            { id: 1, name: 'Brian', created_at: '', approved: true },
            { id: 2, name: 'Casey', created_at: '', approved: true },
          ],
        },
      })
      const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
      await wrapper.find('.ai-panel-hdr').trigger('click')
      await flushPromises()
      await wrapper
        .findAll('button')
        .find((b) => b.text().includes('Report a missed face match'))!
        .trigger('click')
      await flushPromises()
      expect(wrapper.find('#clip-ai-face-report-name').exists()).toBe(true)
      await wrapper
        .findAll('button')
        .find((b) => b.text() === 'Cancel')!
        .trigger('click')
      expect(wrapper.find('#clip-ai-face-report-name').exists()).toBe(false)
      expect(wrapper.text()).toContain('Report a missed face match')
    })

    it('submits a false_positive report for a bypassed clip, naming the matched person', async () => {
      let posted: unknown
      const bypassed = { ...RESULT, face_bypass_applied: true, face_bypass_names: 'Brian' }
      vi.stubGlobal(
        'fetch',
        vi.fn((url: string, opts?: RequestInit) => {
          if (url === '/api/ai/faces/feedback/c1' && opts?.method === 'POST') {
            posted = JSON.parse(opts.body as string)
            return Promise.resolve(jsonResponse({ saved: true }))
          }
          if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(bypassed))
          if (url === '/api/ai/feedback/c1') return Promise.resolve(jsonResponse(null))
          return Promise.reject(new Error(`unexpected ${url}`))
        }),
      )
      const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
      await wrapper.find('.ai-panel-hdr').trigger('click')
      await flushPromises()
      await wrapper
        .findAll('button')
        .find((b) => b.text().includes('Wrong match'))!
        .trigger('click')
      await flushPromises()
      expect(posted).toEqual({ report_type: 'false_positive', note: '', person_name: 'Brian' })
      expect(wrapper.text()).toContain('Reported')
    })

    it('shows a toast and leaves the report button clickable when the report fails to save', async () => {
      vi.stubGlobal(
        'fetch',
        vi.fn((url: string, opts?: RequestInit) => {
          if (url === '/api/ai/faces/feedback/c1' && opts?.method === 'POST')
            return Promise.reject(new Error('network'))
          if (url === '/api/ai/results/c1') return Promise.resolve(jsonResponse(RESULT))
          if (url === '/api/ai/feedback/c1') return Promise.resolve(jsonResponse(null))
          return Promise.reject(new Error(`unexpected ${url}`))
        }),
      )
      const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
      await wrapper.find('.ai-panel-hdr').trigger('click')
      await flushPromises()
      await wrapper
        .findAll('button')
        .find((b) => b.text().includes('Report a missed face match'))!
        .trigger('click')
      await flushPromises()
      expect(wrapper.text()).toContain('Report a missed face match')
      expect(wrapper.text()).not.toContain('Reported')
    })
  })

  it('asks before analyzing once the budget is used up, and stops on "no"', async () => {
    mockFetch({
      '/api/ai/results/c1': null,
      '/api/ai/budget': { enabled: true, paused: false, escalation_paused: true },
    })
    const wrapper = mount(ClipAiPanel, { props: { clipId: 'c1' } })
    await wrapper.find('.ai-panel-hdr').trigger('click')
    await flushPromises()
    const button = wrapper.findAll('button').find((b) => b.text().includes('Analyze Now'))!
    await button.trigger('click')
    await flushPromises()
    useConfirmStore().settle(false)
    await flushPromises()
    expect(fetch).not.toHaveBeenCalledWith('/api/ai/analyze/c1', expect.anything())
  })
})
