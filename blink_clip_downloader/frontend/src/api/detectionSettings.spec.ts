import { afterEach, describe, expect, it, vi } from 'vitest'
import * as client from './client'
import { getDetectionSettings, saveDetectionSettings } from './detectionSettings'

describe('detection settings api', () => {
  afterEach(() => vi.restoreAllMocks())

  it('reads the settings', async () => {
    const get = vi.spyOn(client, 'apiGet').mockResolvedValue({})
    await getDetectionSettings()
    expect(get).toHaveBeenCalledWith('/api/ai/detection-settings')
  })

  it('sends only the changes', async () => {
    const put = vi.spyOn(client, 'apiPut').mockResolvedValue({})
    await saveDetectionSettings({ face_bypass_enabled: false })
    expect(put).toHaveBeenCalledWith('/api/ai/detection-settings', { face_bypass_enabled: false })
  })
})
