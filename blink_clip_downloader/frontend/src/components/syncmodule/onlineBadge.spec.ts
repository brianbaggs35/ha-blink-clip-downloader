import { describe, expect, it } from 'vitest'
import { onlineBadge } from './onlineBadge'

describe('onlineBadge', () => {
  it('says Online or Offline when Blink reports it', () => {
    expect(onlineBadge(true)).toEqual({ severity: 'success', value: 'Online' })
    expect(onlineBadge(false)).toEqual({ severity: 'secondary', value: 'Offline' })
  })

  it('does not call a device offline when Blink does not say', () => {
    expect(onlineBadge(null)).toEqual({ severity: 'secondary', value: 'Status unknown' })
  })
})
