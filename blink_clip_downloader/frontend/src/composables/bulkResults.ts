// What the Library says after a bulk download, export or delete: a true count, and why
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

/** How many of the chosen clips an export holds, and why the others are not in it. */
function exportCounts({ included, leftOut }: ZipExport): { total: number; why: string } {
  const reasons = Object.entries(leftOut) as [ExportLeftOutReason, number][]
  return {
    total: included + reasons.reduce((sum, [, count]) => sum + count, 0),
    why: reasons.map(([reason, count]) => `${count} ${LEFT_OUT_TEXT[reason]}`).join(', '),
  }
}

export function zipMessage(result: ZipExport): BulkMessage {
  const { total, why } = exportCounts(result)
  if (!why) return { text: `Downloaded ${result.included} clip(s) as ZIP`, isError: false }
  return {
    text: `Downloaded ${result.included} of ${total} clip(s) as ZIP. Left out: ${why}. See not-included.txt in the ZIP.`,
    isError: true,
  }
}

export function evidenceMessage(result: ZipExport): BulkMessage {
  const { total, why } = exportCounts(result)
  if (!why) return { text: `Downloaded the evidence package for ${result.included} clip(s)`, isError: false }
  return {
    text: `Downloaded an evidence package for ${result.included} of ${total} clip(s). Left out: ${why}. The report lists them.`,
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
