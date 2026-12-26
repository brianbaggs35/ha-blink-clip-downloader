import { apiGet } from './client'
import type { CameraHealth } from './types'

export function getCameraHealth(): Promise<CameraHealth> {
  return apiGet('/api/camera-health')
}
