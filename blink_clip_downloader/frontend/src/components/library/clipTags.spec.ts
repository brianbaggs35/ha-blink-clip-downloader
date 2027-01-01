import { describe, expect, it } from 'vitest'
import { normalizeTag } from './clipTags'

describe('normalizeTag', () => {
  it('lower-cases, joins words with dashes and drops everything else', () => {
    expect(normalizeTag('  Parcel   Drop! ')).toBe('parcel-drop')
    expect(normalizeTag('night_1-b')).toBe('night_1-b')
  })

  it('gives nothing when nothing usable is left', () => {
    expect(normalizeTag('   ')).toBe('')
    expect(normalizeTag('!?')).toBe('')
  })
})
