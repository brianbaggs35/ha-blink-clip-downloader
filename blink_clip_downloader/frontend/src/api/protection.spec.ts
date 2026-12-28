import { afterEach, describe, expect, it, vi } from 'vitest'
import { getProtectionSummary } from './protection'

describe('protection api', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('reads the protection summary', async () => {
    const fetch = vi.fn(() => Promise.resolve(new Response(JSON.stringify({ available: false }))))
    vi.stubGlobal('fetch', fetch)

    await expect(getProtectionSummary()).resolves.toEqual({ available: false })
    expect(fetch).toHaveBeenCalledWith('/api/storage/protection', {})
  })
})
