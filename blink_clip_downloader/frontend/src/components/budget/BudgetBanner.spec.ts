import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import BudgetBanner from './BudgetBanner.vue'

const PAUSED = {
  enabled: true,
  monthly_usd: 10,
  resets_on: '2027-01-01',
  paused: true,
  escalation_paused: false,
  waiting: 3,
}

function answerWith(...budgets: unknown[]) {
  const queue = [...budgets]
  vi.stubGlobal(
    'fetch',
    vi.fn(() => {
      const next = queue.length > 1 ? queue.shift() : queue[0]
      if (next instanceof Error) return Promise.reject(next)
      return Promise.resolve({ ok: true, json: () => Promise.resolve(next) } as Response)
    }),
  )
}

describe('BudgetBanner', () => {
  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('says analysis is paused and how many clips wait', async () => {
    answerWith(PAUSED)
    const wrapper = mount(BudgetBanner)
    await flushPromises()
    expect(wrapper.text()).toContain('Automatic AI analysis is paused.')
    expect(wrapper.text()).toContain('3 clip(s) are waiting')
    expect(wrapper.text()).toContain('2027-01-01')
    wrapper.unmount()
  })

  it('says when only the second model is paused', async () => {
    answerWith({ ...PAUSED, paused: false, escalation_paused: true })
    const wrapper = mount(BudgetBanner)
    await flushPromises()
    expect(wrapper.text()).toContain('The second AI model is paused.')
    expect(wrapper.text()).toContain('first model')
    wrapper.unmount()
  })

  it('shows nothing when nothing is paused', async () => {
    answerWith({ enabled: false })
    const wrapper = mount(BudgetBanner)
    await flushPromises()
    expect(wrapper.find('[data-testid="budget-banner"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('keeps what it knew when a later check fails', async () => {
    vi.useFakeTimers()
    answerWith(PAUSED, new Error('offline'))
    const wrapper = mount(BudgetBanner)
    await flushPromises()
    await vi.advanceTimersByTimeAsync(30_000)
    expect(fetch).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-testid="budget-banner"]').exists()).toBe(true)
    wrapper.unmount()
  })
})
