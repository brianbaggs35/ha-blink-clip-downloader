import { afterEach, describe, expect, it, vi } from 'vitest'
import '@videojs/html/video/player'
import '@videojs/html/video/skin'

describe('test-setup media tracks', () => {
  afterEach(() => {
    document.body.innerHTML = ''
    vi.restoreAllMocks()
  })

  it.each(['audioTracks', 'videoTracks', 'textTracks'] as const)(
    "gives a media element's %s the EventTarget methods",
    (name) => {
      const video = document.createElement('video')
      const list = video[name] as unknown as EventTarget
      const listener = vi.fn()
      list.addEventListener('change', listener)
      list.dispatchEvent(new Event('change'))
      expect(listener).toHaveBeenCalledTimes(1)
      list.removeEventListener('change', listener)
      list.dispatchEvent(new Event('change'))
      expect(listener).toHaveBeenCalledTimes(1)
      // The same list on every read, not a fresh one that loses its listeners.
      expect(video[name]).toBe(video[name])
    },
  )

  it('lets Video.js attach to a native <video> without logging an error', async () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => {})
    document.body.innerHTML = '<video-player><video-skin><video></video></video-skin></video-player>'
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(error).not.toHaveBeenCalled()
  })
})
