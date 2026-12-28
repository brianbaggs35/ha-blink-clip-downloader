import { describe, expect, it } from 'vitest'
import { deleteMessage, evidenceMessage, zipMessage } from './bulkResults'

const blob = new Blob()
const none = { deleted: [], missing: [], failed: [], drive_failed: 0 }

describe('zipMessage', () => {
  it('counts the clips in a complete export', () => {
    expect(zipMessage({ blob, included: 3, leftOut: {} })).toEqual({
      text: 'Downloaded 3 clip(s) as ZIP',
      isError: false,
    })
  })

  it('says how many were left out and why', () => {
    const { text, isError } = zipMessage({ blob, included: 2, leftOut: { no_file: 1, unreadable: 1, not_found: 1 } })
    expect(isError).toBe(true)
    expect(text).toBe(
      'Downloaded 2 of 5 clip(s) as ZIP. Left out: 1 with no video file, 1 that could not be read, ' +
        '1 no longer in the library. See not-included.txt in the ZIP.',
    )
  })
})

describe('evidenceMessage', () => {
  it('counts the clips in a complete package', () => {
    expect(evidenceMessage({ blob, included: 2, leftOut: {} })).toEqual({
      text: 'Downloaded the evidence package for 2 clip(s)',
      isError: false,
    })
  })

  it('says what was left out and that the report lists it', () => {
    expect(evidenceMessage({ blob, included: 1, leftOut: { no_file: 2 } })).toEqual({
      text: 'Downloaded an evidence package for 1 of 3 clip(s). Left out: 2 with no video file. The report lists them.',
      isError: true,
    })
  })
})

describe('deleteMessage', () => {
  it('counts a complete delete', () => {
    expect(deleteMessage({ ...none, deleted: ['a', 'b'] })).toEqual({ text: 'Deleted 2 clip(s)', isError: false })
  })

  it('names each reason once and reports missing clips and Drive failures', () => {
    const { text, isError } = deleteMessage({
      deleted: ['a'],
      missing: ['b'],
      failed: [
        { id: 'c', reason: 'error' },
        { id: 'd', reason: 'request' },
        { id: 'e', reason: 'error' },
      ],
      drive_failed: 1,
    })
    expect(isError).toBe(true)
    expect(text).toBe(
      'Deleted 1 of 5 clip(s). 3 not deleted and still selected (the add-on hit an error, see its log; ' +
        'the add-on did not answer). 1 already gone from the library. 1 Google Drive copy(ies) could not be removed',
    )
  })

  it('does not call a clip that was already gone an error', () => {
    expect(deleteMessage({ ...none, missing: ['a'] })).toEqual({
      text: 'Deleted 0 of 1 clip(s). 1 already gone from the library',
      isError: false,
    })
  })

  it('flags a Drive copy that stayed behind even when every clip went', () => {
    expect(deleteMessage({ ...none, deleted: ['a'], drive_failed: 1 }).isError).toBe(true)
  })
})
