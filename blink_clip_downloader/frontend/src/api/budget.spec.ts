import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { getAiBudget, saveAiBudget } from './budget'

describe('budget api', () => {
  beforeEach(() => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve({ enabled: true }) } as Response)),
    )
  })
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('reads the budget', async () => {
    await expect(getAiBudget()).resolves.toEqual({ enabled: true })
    expect(fetch).toHaveBeenCalledWith('/api/ai/budget', {})
  })

  it('saves the budget', async () => {
    await saveAiBudget({ monthly_usd: 10, at_limit: 'pause' })
    expect(fetch).toHaveBeenCalledWith(
      '/api/ai/budget',
      expect.objectContaining({ method: 'PUT', body: '{"monthly_usd":10,"at_limit":"pause"}' }),
    )
  })
})
