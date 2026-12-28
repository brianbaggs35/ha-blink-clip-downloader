import { apiDelete, apiGet, apiPost, apiPut } from './client'
import type { ArchiveAgeLimit, ArchiveClipsResponse, ArchiveExpiry, ArchiveGroup } from './types'

export interface ArchiveGroupFilters {
  camera?: string
  since?: string
  until?: string
}

function buildQuery(filters: ArchiveGroupFilters): string {
  const params = new URLSearchParams()
  if (filters.camera) params.set('camera', filters.camera)
  if (filters.since) params.set('since', filters.since)
  if (filters.until) params.set('until', filters.until)
  const qs = params.toString()
  return qs ? `?${qs}` : ''
}

export function getArchiveGroups(filters: ArchiveGroupFilters = {}): Promise<ArchiveGroup[]> {
  return apiGet(`/api/storage/archives${buildQuery(filters)}`)
}

export interface ArchiveClipFilters {
  archivePath: string
  camera?: string
  since?: string
  until?: string
  limit?: number
  offset?: number
}

export function getArchiveClips(filters: ArchiveClipFilters): Promise<ArchiveClipsResponse> {
  const params = new URLSearchParams({ archive_path: filters.archivePath })
  if (filters.camera) params.set('camera', filters.camera)
  if (filters.since) params.set('since', filters.since)
  if (filters.until) params.set('until', filters.until)
  if (filters.limit !== undefined) params.set('limit', String(filters.limit))
  if (filters.offset !== undefined) params.set('offset', String(filters.offset))
  return apiGet(`/api/storage/archive-clips?${params.toString()}`)
}

/** Sweeps everything currently eligible for archiving immediately, instead
 * of waiting for the next poll cycle. */
export function runArchiveNow(): Promise<{ archived: number }> {
  return apiPost('/api/storage/archive/run-now')
}

/** Deletes an entire archive ZIP: every clip stored in it, their Google
 * Drive backups, and the ZIP file itself. `unrecorded` deletes a ZIP listed
 * with no clips, and is refused if it has gained some since. */
export function deleteArchive(
  archivePath: string,
  unrecorded = false,
): Promise<{
  deleted_clips: number
  gdrive_deleted: number
}> {
  const flag = unrecorded ? '&unrecorded=true' : ''
  return apiDelete(`/api/storage/archive?archive_path=${encodeURIComponent(archivePath)}${flag}`)
}

/** The age limit for monthly archives, and what it will delete next. */
export function getArchiveAgeLimit(): Promise<ArchiveAgeLimit> {
  return apiGet('/api/storage/archive/retention')
}

/** What a limit of *days* would delete, saving nothing. */
export function previewArchiveAgeLimit(days: number): Promise<ArchiveExpiry> {
  return apiPost('/api/storage/archive/retention/preview', { retention_days: days })
}

/** Saves the limit; 0 keeps every archive. */
export function saveArchiveAgeLimit(days: number): Promise<{ saved: boolean }> {
  return apiPut('/api/storage/archive/retention', { retention_days: days })
}
