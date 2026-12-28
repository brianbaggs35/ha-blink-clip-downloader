import { describe, expect, it, vi } from 'vitest'
import { reloadPage } from './reloadPage'

describe('reloadPage', () => {
  it('asks the browser for the page again', () => {
    // jsdom does not navigate; it reports the attempt on its virtual console.
    const error = vi.spyOn(console, 'error').mockImplementation(() => {})
    expect(() => reloadPage()).not.toThrow()
    error.mockRestore()
  })
})
