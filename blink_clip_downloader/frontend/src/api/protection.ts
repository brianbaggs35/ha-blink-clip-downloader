import { apiGet } from './client'

export interface ProtectedUsage {
  count: number
  bytes: number
}

/** What cleanup keeps (blink_downloader/clip_protection.py's summary). Only
 *  `available` is present when the server has no protection service. */
export interface ProtectionSummary {
  available: boolean
  keep_suspicious: boolean
  full_action: 'stop' | 'delete_oldest'
  quota_bytes: number
  used_bytes: number
  protected: ProtectedUsage
  starred: ProtectedUsage
  suspicious: ProtectedUsage
  pending_upload: ProtectedUsage
}

export function getProtectionSummary(): Promise<ProtectionSummary> {
  return apiGet('/api/storage/protection')
}
