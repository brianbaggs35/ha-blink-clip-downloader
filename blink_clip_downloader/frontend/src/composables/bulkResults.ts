// What the Library says after a bulk download or delete: a true count, and why
// anything was left out.
import type { BulkDeleteResult, DeleteFailureReason, ExportLeftOutReason, ZipExport } from '../api/clips'

export interface BulkMessage {
  text: string
  /** Something was not done that was asked for. */
  isError: boolean
}

const LEFT_OUT_TEXT: Record<ExportLeftOutReason, string> = {
  not_found: 'no longer in the library',
  no_file: 'with no video file',
  unreadable: 'that could not be read',
}

const NOT_DELETED_TEXT: Record<DeleteFailureReason, string> = {
  file: 'the video file could not be removed',
  error: 'the add-on hit an error, see its log',
  request: 'the add-on did not answer',
}

export function zipMessage({ included, leftOut }: ZipExport): BulkMessage {
  const reasons = Object.entries(leftOut) as [ExportLeftOutReason, number][]
  if (!reasons.length) return { text: `Downloaded ${included} clip(s) as ZIP`, isError: false }
  const total = included + reasons.reduce((sum, [, count]) => sum + count, 0)
  const why = reasons.map(([reason, count]) => `${count} ${LEFT_OUT_TEXT[reason]}`).join(', ')
  return {
    text: `Downloaded ${included} of ${total} clip(s) as ZIP. Left out: ${why}. See not-included.txt in the ZIP.`,
    isError: true,
  }
}

export function deleteMessage({ deleted, missing, failed, drive_failed }: BulkDeleteResult): BulkMessage {
  const total = deleted.length + missing.length + failed.length
  const count = deleted.length === total ? `${total}` : `${deleted.length} of ${total}`
  const parts = [`Deleted ${count} clip(s)`]
  if (failed.length) {
    const why = [...new Set(failed.map((f) => NOT_DELETED_TEXT[f.reason]))].join('; ')
    parts.push(`${failed.length} not deleted and still selected (${why})`)
  }
  if (missing.length) parts.push(`${missing.length} already gone from the library`)
  if (drive_failed) parts.push(`${drive_failed} Google Drive copy(ies) could not be removed`)
  return { text: parts.join('. '), isError: failed.length > 0 || drive_failed > 0 }
}
