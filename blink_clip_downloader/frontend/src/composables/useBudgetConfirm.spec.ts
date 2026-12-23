import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { useConfirmStore } from '../stores/confirm'
import { useBudgetConfirm } from './useBudgetConfirm'

function answerWith(budget: unknown) {
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve(budget) } as Response)),
  )
}

describe('useBudgetConfirm', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('goes ahead without asking while the budget has room', async () => {
    answerWith({ enabled: true, paused: false, escalation_paused: false })
    await expect(useBudgetConfirm()()).resolves.toBe(true)
    expect(useConfirmStore().open).toBe(false)
  })

  it('goes ahead when the budget cannot be read', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new Error('offline'))),
    )
    await expect(useBudgetConfirm()()).resolves.toBe(true)
  })

  it.each([true, false])('asks once the budget is used up and returns the answer %s', async (answer) => {
    answerWith({ enabled: true, paused: true })
    const result = useBudgetConfirm()()
    await flushPromises()
    expect(useConfirmStore().open).toBe(true)
    useConfirmStore().settle(answer)
    await expect(result).resolves.toBe(answer)
  })
})
