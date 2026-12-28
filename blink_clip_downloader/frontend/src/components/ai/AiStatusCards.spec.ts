import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import AiStatusCards from './AiStatusCards.vue'
import AnalysisFailuresModal from './AnalysisFailuresModal.vue'
import type { AiStatus } from '../../api/types'

function jsonResponse(body: unknown) {
  return {
    ok: true,
    status: 200,
    statusText: 'OK',
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(JSON.stringify(body)),
  } as Response
}

function baseStatus(overrides: Partial<AiStatus> = {}): AiStatus {
  return {
    enabled: true,
    prompt_debug_enabled: false,
    smtp_configured: false,
    analysis_stats: {
      total_analyzed: 12,
      suspicious_count: 2,
      total_frames_analyzed: 0,
      frames_analyzed_today: 0,
      last_analysis: '2026-01-05T10:00:00Z',
    },
    ...overrides,
  }
}

describe('AiStatusCards', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })
  afterEach(() => {
    vi.unstubAllGlobals()
    // AnalysisFailuresModal's Dialog teleports its content to document.body
    // -- without clearing it, a previous test's dialog content lingers and
    // pollutes a later test's document.body assertions.
    document.body.innerHTML = ''
  })

  it('shows "Always active" when the queue reports no schedule window', () => {
    const wrapper = mount(AiStatusCards, {
      props: {
        status: baseStatus({
          queue: {
            pending: 0,
            processing: 0,
            completed: 0,
            failed: 0,
            in_schedule: true,
            min_confidence: 0.5,
            schedule_start: null,
            schedule_end: null,
          },
        }),
      },
    })
    expect(wrapper.text()).toContain('Always active')
  })

  it('shows a loading placeholder when no queue data is present yet', () => {
    const wrapper = mount(AiStatusCards, { props: { status: baseStatus() } })
    expect(wrapper.text()).toContain('Loading')
  })

  it('shows the schedule window and active/waiting state', () => {
    const wrapper = mount(AiStatusCards, {
      props: {
        status: baseStatus({
          queue: {
            pending: 3,
            processing: 1,
            completed: 5,
            failed: 0,
            in_schedule: true,
            min_confidence: 0.5,
            schedule_start: '08:00',
            schedule_end: '20:00',
          },
        }),
      },
    })
    expect(wrapper.text()).toContain('08:00 – 20:00')
    expect(wrapper.text()).toContain('🟢 Active')
  })

  it('shows Waiting when outside the schedule window', () => {
    const wrapper = mount(AiStatusCards, {
      props: {
        status: baseStatus({
          queue: {
            pending: 0,
            processing: 0,
            completed: 0,
            failed: 0,
            in_schedule: false,
            min_confidence: 0.5,
            schedule_start: '08:00',
            schedule_end: '20:00',
          },
        }),
      },
    })
    expect(wrapper.text()).toContain('🔴 Waiting')
  })

  it('shows queue counts', () => {
    const wrapper = mount(AiStatusCards, {
      props: {
        status: baseStatus({
          queue: {
            pending: 3,
            processing: 1,
            completed: 5,
            failed: 2,
            in_schedule: true,
            min_confidence: 0.5,
            schedule_start: null,
            schedule_end: null,
          },
        }),
      },
    })
    expect(wrapper.text()).toContain('3')
    expect(wrapper.text()).toContain('1')
    expect(wrapper.text()).toContain('5')
    expect(wrapper.text()).toContain('2')
  })

  it('shows analysis stats and formats last-analyzed time', () => {
    const wrapper = mount(AiStatusCards, { props: { status: baseStatus() } })
    expect(wrapper.text()).toContain('12')
    expect(wrapper.text()).toContain('2')
    expect(wrapper.text()).toContain(new Date('2026-01-05T10:00:00Z').toLocaleString())
  })

  it('shows an em dash when nothing has been analyzed yet', () => {
    const wrapper = mount(AiStatusCards, {
      props: {
        status: baseStatus({
          analysis_stats: {
            total_analyzed: 0,
            suspicious_count: 0,
            total_frames_analyzed: 0,
            frames_analyzed_today: 0,
            last_analysis: null,
          },
        }),
      },
    })
    expect(wrapper.text()).toContain('—')
  })

  it('disables the Failed stat button when there are no failures', () => {
    const wrapper = mount(AiStatusCards, {
      props: {
        status: baseStatus({
          queue: {
            pending: 0,
            processing: 0,
            completed: 0,
            failed: 0,
            in_schedule: true,
            min_confidence: 0.5,
            schedule_start: null,
            schedule_end: null,
          },
        }),
      },
    })
    expect(wrapper.find('.failed-stat-btn').attributes('disabled')).toBeDefined()
  })

  it('clicking the Failed stat button opens the failures modal, which can then be closed', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse([]))),
    )
    const wrapper = mount(AiStatusCards, {
      props: {
        status: baseStatus({
          queue: {
            pending: 0,
            processing: 0,
            completed: 0,
            failed: 3,
            in_schedule: true,
            min_confidence: 0.5,
            schedule_start: null,
            schedule_end: null,
          },
        }),
      },
    })
    const button = wrapper.find('.failed-stat-btn')
    expect(button.attributes('disabled')).toBeUndefined()

    await button.trigger('click')
    await flushPromises()
    const body = new DOMWrapper(document.body)
    expect(body.text()).toContain('Failed Analyses')

    await wrapper.findComponent({ name: 'Dialog' }).vm.$emit('update:visible', false)
    await flushPromises()
    expect(body.text()).not.toContain('Failed Analyses')
  })

  it('passes a retry in the failures modal up to the page, so the counts reload', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse([]))),
    )
    const wrapper = mount(AiStatusCards, {
      props: {
        status: baseStatus({
          queue: {
            pending: 0,
            processing: 0,
            completed: 0,
            failed: 1,
            in_schedule: true,
            min_confidence: 0.5,
            schedule_start: null,
            schedule_end: null,
          },
        }),
      },
    })
    await wrapper.find('.failed-stat-btn').trigger('click')
    wrapper.findComponent(AnalysisFailuresModal).vm.$emit('retried')
    expect(wrapper.emitted('retried')).toHaveLength(1)
  })

  it.each([
    [0, null],
    [1, '1 older clip was not analyzed automatically.'],
    [7, '7 older clips were not analyzed automatically.'],
  ])('says how many clips the backlog limit left unanalyzed (%i)', (skipped, text) => {
    const wrapper = mount(AiStatusCards, {
      props: {
        status: baseStatus({
          queue: {
            pending: 0,
            processing: 0,
            completed: 0,
            failed: 0,
            skipped,
            in_schedule: true,
            min_confidence: 0.5,
            schedule_start: null,
            schedule_end: null,
          },
        }),
      },
    })

    const note = wrapper.find('.skipped-note')
    expect(note.exists() ? note.text().replace(/\s+/g, ' ').split(' Open ')[0] : null).toBe(text)
  })

  it.each([
    [1, '1 minute'],
    [45, '45 minutes'],
    [60, '1 hour'],
    [47 * 60, '47 hours'],
    [72 * 60, '3 days'],
    [-5, '0 minutes'],
  ])('says how long ago the oldest waiting clip was recorded (%i minutes)', (minutes, age) => {
    vi.useFakeTimers({ now: new Date('2026-06-10T12:00:00Z') })
    const wrapper = mount(AiStatusCards, {
      props: {
        status: baseStatus({
          queue: {
            pending: 3,
            processing: 0,
            completed: 0,
            failed: 0,
            oldest_pending: new Date(Date.now() - minutes * 60_000).toISOString(),
            in_schedule: true,
            min_confidence: 0.5,
            schedule_start: null,
            schedule_end: null,
          },
        }),
      },
    })

    expect(wrapper.find('.oldest-note').text()).toContain(`The oldest waiting clip was recorded ${age} ago.`)
    vi.useRealTimers()
  })

  it('leaves the oldest clip note out when nothing is waiting', () => {
    const wrapper = mount(AiStatusCards, { props: { status: baseStatus() } })
    expect(wrapper.find('.oldest-note').exists()).toBe(false)
  })
})
