import { afterEach, describe, expect, it, vi } from 'vitest'
import { getNotificationStatus } from './notifications'

describe('notifications api', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it('getNotificationStatus()', async () => {
    const body = { channels: {} }
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        statusText: 'OK',
        json: () => Promise.resolve(body),
        text: () => Promise.resolve(JSON.stringify(body)),
      } as Response),
    )
    await expect(getNotificationStatus()).resolves.toEqual(body)
    expect(fetch).toHaveBeenCalledWith('/api/notifications/status', {})
  })
})
