import { describe, expect, it, vi } from 'vitest'
import * as client from './client'
import { getDashboard } from './dashboard'

describe('dashboard api', () => {
  it('reads the dashboard figures', async () => {
    const get = vi.spyOn(client, 'apiGet').mockResolvedValue({})
    await getDashboard()
    expect(get).toHaveBeenCalledWith('/api/dashboard')
  })
})
