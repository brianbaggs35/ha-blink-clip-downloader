import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { fakeSystemTheme } from '../hostTheme.fixtures'
import { useThemeStore } from './theme'

describe('useThemeStore', () => {
  let system: ReturnType<typeof fakeSystemTheme>

  beforeEach(() => {
    localStorage.clear()
    system = fakeSystemTheme(true)
    setActivePinia(createPinia())
  })

  afterEach(() => vi.restoreAllMocks())

  it('starts with the surrounding look when nothing is stored', () => {
    expect(useThemeStore().isDark).toBe(true)
    system.set(false)
    setActivePinia(createPinia())
    expect(useThemeStore().isDark).toBe(false)
  })

  it('respects a stored preference over the surroundings', () => {
    localStorage.setItem('blink_theme', 'light')
    expect(useThemeStore().isDark).toBe(false)
  })

  it('treats an unreadable stored value as no preference', () => {
    localStorage.setItem('blink_theme', 'purple')
    expect(useThemeStore().isDark).toBe(true)
  })

  it('toggle() keeps a look that differs and forgets one that matches', () => {
    const store = useThemeStore()
    store.toggle()
    expect(store.isDark).toBe(false)
    expect(localStorage.getItem('blink_theme')).toBe('light')

    store.toggle()
    expect(store.isDark).toBe(true)
    expect(localStorage.getItem('blink_theme')).toBeNull()
  })

  it('follow() keeps up with the surroundings until a look is picked', () => {
    const store = useThemeStore()
    const stop = store.follow()

    system.set(false)
    expect(store.isDark).toBe(false)

    store.toggle()
    system.set(true)
    system.set(false)
    expect(store.isDark).toBe(true)

    store.toggle()
    system.set(true)
    expect(store.isDark).toBe(true)
    stop()
    system.set(false)
    expect(store.isDark).toBe(true)
  })

  it('follow() catches up with a change made before it started', () => {
    const store = useThemeStore()
    system.set(false)
    store.follow()()
    expect(store.isDark).toBe(false)
  })
})
