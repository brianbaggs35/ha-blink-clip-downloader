import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fakeHomeAssistant, fakeSystemTheme } from './hostTheme.fixtures'
import { surroundingsAreDark, watchSurroundings } from './hostTheme'

describe('hostTheme', () => {
  let system: ReturnType<typeof fakeSystemTheme>
  let ha: ReturnType<typeof fakeHomeAssistant> | undefined

  beforeEach(() => {
    system = fakeSystemTheme(false)
  })

  afterEach(() => {
    ha?.remove()
    ha = undefined
    vi.restoreAllMocks()
  })

  it('follows the device when the app is not in a frame', () => {
    expect(surroundingsAreDark()).toBe(false)
    system.set(true)
    expect(surroundingsAreDark()).toBe(true)
  })

  it('follows the colour Home Assistant paints, whatever the device says', () => {
    ha = fakeHomeAssistant('#111111')
    expect(surroundingsAreDark()).toBe(true)
    system.set(true)
    ha.paint('#fafafa')
    expect(surroundingsAreDark()).toBe(false)
  })

  it('looks past a frame between the app and Home Assistant', () => {
    ha = fakeHomeAssistant('#111111', { nested: true })
    expect(surroundingsAreDark()).toBe(true)
  })

  it('goes by the declared colour scheme when nothing is painted', () => {
    ha = fakeHomeAssistant('')
    ha.scheme('dark')
    expect(surroundingsAreDark()).toBe(true)
    system.set(true)
    ha.scheme('light')
    expect(surroundingsAreDark()).toBe(false)
  })

  it('follows the device when Home Assistant says neither', () => {
    ha = fakeHomeAssistant('')
    ha.scheme('dark light')
    system.set(true)
    expect(surroundingsAreDark()).toBe(true)
  })

  it('ignores a frame that is not Home Assistant', () => {
    ha = fakeHomeAssistant('#111111', { isHomeAssistant: false })
    expect(surroundingsAreDark()).toBe(false)
  })

  it('follows the device when the surrounding page cannot be read', () => {
    ha = fakeHomeAssistant('#111111', { crossOrigin: true })
    expect(surroundingsAreDark()).toBe(false)
  })

  it('reports changes of the device and of Home Assistant until stopped', async () => {
    ha = fakeHomeAssistant('#111111')
    const onChange = vi.fn()
    const stop = watchSurroundings(onChange)

    system.set(true)
    expect(onChange).toHaveBeenCalledTimes(1)
    ha.paint('#fafafa')
    await vi.waitFor(() => expect(onChange).toHaveBeenCalledTimes(2))

    stop()
    system.set(false)
    ha.paint('#111111')
    await new Promise((resolve) => setTimeout(resolve))
    expect(onChange).toHaveBeenCalledTimes(2)
  })

  it('stops by itself when the page goes away for good', () => {
    const onChange = vi.fn()
    watchSurroundings(onChange)
    window.dispatchEvent(new PageTransitionEvent('pagehide', { persisted: true }))
    system.set(true)
    expect(onChange).toHaveBeenCalledTimes(1)

    window.dispatchEvent(new PageTransitionEvent('pagehide', { persisted: false }))
    system.set(false)
    expect(onChange).toHaveBeenCalledTimes(1)
  })
})
