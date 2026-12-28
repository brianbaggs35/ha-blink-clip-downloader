import { apiDelete, apiGet, apiPost, apiPostForBlob, apiPut } from './client'
import { INGRESS_ROOT } from '../env'
import type { ActivityRow, CameraStat, ClipDetail, ClipListItem, LibraryStats } from './types'

export type SortOrder = 'newest' | 'oldest' | 'camera' | 'size' | 'duration' | 'relevance'

export interface ClipFilters {
  camera?: string
  since?: string
  until?: string
  /** One day, `YYYY-MM-DD`, in the add-on's time zone; replaces `since`/`until`. */
  date?: string
  starred?: boolean
  source?: string
  tag?: string
  search?: string
  /** `relevance` puts the best match of `search` first. */
  sort?: SortOrder
  limit?: number
  offset?: number
  notified?: boolean
  recognized?: boolean
  archived?: boolean
  /** List archived clips too (`archived=all`); `archived: true` still means only those. */
  includeArchived?: boolean
  archivePath?: string
}

// Sent only when actually set (falsy/empty means "no filter"), verbatim
// string value, same key name as the filter itself.
const STRING_FILTER_FIELDS = ['camera', 'since', 'until', 'date', 'source', 'tag', 'search', 'sort'] as const

// Sent only when true (there's no "explicitly false" state for these,
// unlike `starred` below) as the literal string '1'.
const TRUE_ONLY_FLAG_FIELDS = ['notified', 'recognized', 'archived'] as const

function buildQuery(filters: ClipFilters): string {
  const params = new URLSearchParams()
  for (const field of STRING_FILTER_FIELDS) {
    const value = filters[field]
    if (value) params.set(field, value)
  }
  for (const field of TRUE_ONLY_FLAG_FIELDS) {
    if (filters[field]) params.set(field, '1')
  }
  // starred has a meaningful explicit-false state ("only unstarred
  // clips"), so it's checked against undefined rather than truthiness.
  if (filters.includeArchived && !filters.archived) params.set('archived', 'all')
  if (filters.starred !== undefined) params.set('starred', filters.starred ? '1' : '0')
  if (filters.limit !== undefined) params.set('limit', String(filters.limit))
  if (filters.offset !== undefined) params.set('offset', String(filters.offset))
  if (filters.archivePath) params.set('archive_path', filters.archivePath)
  const qs = params.toString()
  return qs ? `?${qs}` : ''
}

export function listClips(filters: ClipFilters = {}): Promise<ClipListItem[]> {
  return apiGet(`/api/clips${buildQuery(filters)}`)
}

export function getClip(id: string): Promise<ClipDetail> {
  return apiGet(`/api/clips/${id}`)
}

export function deleteClip(id: string): Promise<{ deleted: boolean; gdrive_deleted: boolean | null }> {
  return apiDelete(`/api/clips/${id}`)
}

export function starClip(id: string, starred: boolean): Promise<{ id: string; starred: boolean }> {
  return apiPut(`/api/clips/${id}/star`, { starred })
}

export function setClipTags(id: string, tags: string[]): Promise<{ id: string; tags: string[] }> {
  return apiPut(`/api/clips/${id}/tags`, { tags })
}

/** Longest note a clip takes (media_server/library.py's MAX_NOTE_CHARS). */
export const CLIP_NOTE_MAX = 500

/** Save the note on a clip; an empty note removes it. */
export function setClipNote(id: string, note: string): Promise<{ id: string; note: string }> {
  return apiPut(`/api/clips/${id}/note`, { note })
}

export function clipStreamUrl(id: string): string {
  return `${INGRESS_ROOT}/api/clips/${id}/stream`
}

export function clipThumbUrl(id: string): string {
  return `${INGRESS_ROOT}/api/clips/${id}/thumb`
}

export function getCameras(): Promise<CameraStat[]> {
  return apiGet('/api/cameras')
}

export function getStats(): Promise<LibraryStats> {
  return apiGet('/api/stats')
}

export function getActivity(days = 7): Promise<ActivityRow[]> {
  return apiGet(`/api/activity?days=${days}`)
}

export function getTags(): Promise<string[]> {
  return apiGet('/api/tags')
}

/** Why a selected clip is not in an export (clip_export.py's reasons). */
export type ExportLeftOutReason = 'not_found' | 'no_file' | 'unreadable'

export interface ZipExport {
  blob: Blob
  /** How many clips the ZIP holds. */
  included: number
  /** How many it left out, for each reason. */
  leftOut: Partial<Record<ExportLeftOutReason, number>>
}

async function exportClips(path: string, body: { ids: string[] } & Record<string, unknown>): Promise<ZipExport> {
  const { blob, headers } = await apiPostForBlob(path, body)
  return {
    blob,
    included: Number(headers.get('X-Export-Clips') ?? body.ids.length),
    leftOut: JSON.parse(headers.get('X-Export-Left-Out') ?? '{}') as ZipExport['leftOut'],
  }
}

export function exportZip(ids: string[]): Promise<ZipExport> {
  return exportClips('/api/clips/export-zip', { ids })
}

/** What goes into an evidence package besides the videos, stills and report. */
export interface EvidenceOptions {
  includeAi: boolean
  includeNames: boolean
  note: string
}

/** Longest note a package takes (evidence_export.py's MAX_NOTE_CHARS). */
export const EVIDENCE_NOTE_MAX = 4000

export function exportEvidence(ids: string[], options: EvidenceOptions): Promise<ZipExport> {
  return exportClips('/api/clips/export-evidence', {
    ids,
    include_ai: options.includeAi,
    include_names: options.includeNames,
    note: options.note,
  })
}

/** Why a clip was not deleted; `request` means no answer came back for it. */
export type DeleteFailureReason = 'file' | 'error' | 'request'

export interface BulkDeleteResult {
  deleted: string[]
  /** Already gone from the library. */
  missing: string[]
  failed: { id: string; reason: DeleteFailureReason }[]
  /** Deleted here, but the Google Drive copy could not be removed. */
  drive_failed: number
}

// Small enough that one request finishes well inside any proxy's timeout even
// when every clip also has a Google Drive copy to remove.
const DELETE_BATCH = 50

/** Delete several clips, a batch at a time. Never rejects: a batch that gets no
 * answer comes back as failed, so the result accounts for every id. */
export async function deleteClips(ids: string[]): Promise<BulkDeleteResult> {
  const total: BulkDeleteResult = { deleted: [], missing: [], failed: [], drive_failed: 0 }
  for (let start = 0; start < ids.length; start += DELETE_BATCH) {
    const batch = ids.slice(start, start + DELETE_BATCH)
    try {
      const result = await apiPost<BulkDeleteResult>('/api/clips/bulk-delete', { ids: batch })
      total.deleted.push(...result.deleted)
      total.missing.push(...result.missing)
      total.failed.push(...result.failed)
      total.drive_failed += result.drive_failed
    } catch {
      total.failed.push(...batch.map((id) => ({ id, reason: 'request' as const })))
    }
  }
  return total
}

export function downloadNow(): Promise<{ triggered: boolean }> {
  return apiPost('/api/download-now')
}
