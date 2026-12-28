import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import BudgetCard from './BudgetCard.vue'
import { useToastStore } from '../../stores/toast'
import type { AiBudget } from '../../api/types'

function budget(overrides: Partial<AiBudget> = {}): AiBudget {
  return {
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
    ...overrides,
  }
}

function response(body: unknown, ok = true) {
  return {
    ok,
    status: ok ? 200 : 500,
    statusText: 'x',
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(JSON.stringify(body)),
  } as Response
}

let current: AiBudget
let saved: (settings: unknown) => Response

async function mounted() {
  const wrapper = mount(BudgetCard)
  await flushPromises()
  return wrapper
}

describe('BudgetCard', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    current = budget()
    saved = () => response(current)
    vi.stubGlobal(
      'fetch',
      vi.fn((_url: string, opts?: RequestInit) =>
        Promise.resolve(opts?.method === 'PUT' ? saved(JSON.parse(String(opts.body))) : response(current)),
      ),
    )
  })
  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('shows what has been used of the budget', async () => {
    const wrapper = await mounted()
    expect(wrapper.find('[data-testid="budget-spent"]').text()).toBe('December: $8.10 of $10.00')
    expect(wrapper.text()).toContain('81%')
    wrapper.unmount()
  })

  it('shows the month so far when no budget is set', async () => {
    current = budget({ monthly_usd: 0, level: 'off', spent_usd: 2 })
    const wrapper = await mounted()
    expect(wrapper.find('[data-testid="budget-spent"]').text()).toBe('December: $2.00 so far')
    expect(wrapper.find('.p-progressbar').exists()).toBe(false)
    wrapper.unmount()
  })

  it.each([
    ['limit', 'p-tag-danger'],
    ['ok', 'p-tag-success'],
  ] as const)('colours the %s level', async (level, cssClass) => {
    current = budget({ level })
    const wrapper = await mounted()
    expect(wrapper.find('.p-tag').classes()).toContain(cssClass)
    wrapper.unmount()
  })

  it('is not there when AI is off', async () => {
    current = budget({ enabled: false })
    const wrapper = await mounted()
    expect(wrapper.find('[data-testid="budget-card"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('says a local provider has nothing to budget', async () => {
    current = budget({ paid: false })
    const wrapper = await mounted()
    expect(wrapper.find('[data-testid="budget-free"]').exists()).toBe(true)
    expect(wrapper.find('#budget-amount').exists()).toBe(false)
    wrapper.unmount()
  })

  it('says a model with no known price cannot be budgeted instead of showing $0', async () => {
    current = budget({ can_budget: false, spent_usd: 0, unpriced_models: ['gpt-oss:120b'] })
    const wrapper = await mounted()
    expect(wrapper.find('[data-testid="budget-unpriced"]').text()).toContain('gpt-oss:120b')
    expect(wrapper.find('[data-testid="budget-spent"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('says which spending is left out, and what is paused', async () => {
    current = budget({ unpriced_models: ['a', 'b'], paused: true, waiting: 4 })
    const wrapper = await mounted()
    expect(wrapper.text()).toContain('Spending on a, b is not counted')
    expect(wrapper.text()).toContain('4 clip(s) are waiting')
    wrapper.unmount()
  })

  it('says when only the escalation model is paused', async () => {
    current = budget({ escalation_paused: true })
    const wrapper = await mounted()
    expect(wrapper.text()).toContain('The second (escalation) model is paused')
    wrapper.unmount()
  })

  it('saves the amount and the choice, and keeps an edit through a poll', async () => {
    vi.useFakeTimers()
    const sent: unknown[] = []
    saved = (settings) => {
      sent.push(settings)
      current = budget({ monthly_usd: 25, at_limit: 'pause' })
      return response(current)
    }
    const wrapper = await mounted()
    const input = wrapper.find<HTMLInputElement>('#budget-amount')
    await wrapper.findComponent({ name: 'InputNumber' }).vm.$emit('update:modelValue', 25)
    await wrapper.findComponent({ name: 'InputNumber' }).vm.$emit('input', { value: 25 })
    await wrapper
      .find('#budget-at-limit')
      .element.closest('.p-select')!
      .querySelector('.p-select-label')!
      .dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await flushPromises()
    const option = [...document.body.querySelectorAll('[role="option"]')].find(
      (el) => el.getAttribute('aria-label') === 'Pause automatic analysis',
    ) as HTMLElement
    await new DOMWrapper(option).trigger('click')
    await vi.advanceTimersByTimeAsync(10_000)
    expect(input.element.value).toBe('25')

    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Save Budget')!
      .trigger('click')
    await flushPromises()
    expect(sent).toEqual([{ monthly_usd: 25, at_limit: 'pause' }])
    expect(useToastStore().message).toBe('Budget saved')
    wrapper.unmount()
  })

  it('sends 0 for an emptied amount', async () => {
    const sent: unknown[] = []
    saved = (settings) => {
      sent.push(settings)
      return response(current)
    }
    const wrapper = await mounted()
    await wrapper.findComponent({ name: 'InputNumber' }).vm.$emit('update:modelValue', null)
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Save Budget')!
      .trigger('click')
    await flushPromises()
    expect(sent).toEqual([{ monthly_usd: 0, at_limit: 'warn' }])
    wrapper.unmount()
  })

  it.each([
    [{ error: 'Disk is full.' }, 'Could not save the budget: Disk is full.'],
    [{}, 'Could not save the budget'],
  ])('reports a failed save %o', async (body, message) => {
    saved = () => response(body, false)
    const wrapper = await mounted()
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'Save Budget')!
      .trigger('click')
    await flushPromises()
    expect(useToastStore().message).toContain(message)
    wrapper.unmount()
  })

  it('keeps the last figures when a poll fails', async () => {
    vi.useFakeTimers()
    const wrapper = await mounted()
    vi.mocked(fetch).mockRejectedValue(new Error('offline'))
    await vi.advanceTimersByTimeAsync(10_000)
    expect(wrapper.text()).toContain('$8.10')
    wrapper.unmount()
  })
})
