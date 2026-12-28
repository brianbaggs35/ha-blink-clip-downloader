/** Stand-ins for the device's theme and for the Home Assistant page around the
 *  app, which jsdom has neither of. Test-only. */
import { vi } from 'vitest'

export function fakeSystemTheme(dark: boolean) {
  const listeners = new Set<() => void>()
  const media = {
    matches: dark,
    addEventListener: (_type: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_type: string, listener: () => void) => listeners.delete(listener),
  }
  vi.spyOn(window, 'matchMedia').mockReturnValue(media as unknown as MediaQueryList)
  return {
    set(value: boolean) {
      media.matches = value
      listeners.forEach((listener) => listener())
    },
  }
}

interface Options {
  isHomeAssistant?: boolean
  crossOrigin?: boolean
  nested?: boolean
}

export function fakeHomeAssistant(background: string, options: Options = {}) {
  const host = document.body.appendChild(document.createElement('iframe'))
  const page = host.contentDocument as Document
  if (options.isHomeAssistant !== false) page.body.appendChild(page.createElement('home-assistant'))
  const paint = (colour: string) => {
    page.documentElement.style.backgroundColor = colour
  }
  paint(background)

  const top = { document: page } as unknown as { document: Document; parent: unknown }
  top.parent = top
  if (options.crossOrigin) {
    Object.defineProperty(top, 'document', {
      get() {
        throw new DOMException('Blocked', 'SecurityError')
      },
    })
  }
  const between = { document: document.implementation.createHTMLDocument(), parent: top }
  const ownParent = Object.getOwnPropertyDescriptor(window, 'parent') as PropertyDescriptor
  Object.defineProperty(window, 'parent', { value: options.nested ? between : top, configurable: true })

  return {
    paint,
    scheme(content: string) {
      let meta = page.querySelector('meta[name="color-scheme"]')
      if (!meta) {
        meta = page.head.appendChild(page.createElement('meta'))
        meta.setAttribute('name', 'color-scheme')
      }
      meta.setAttribute('content', content)
    },
    remove() {
      Object.defineProperty(window, 'parent', ownParent)
      host.remove()
    },
  }
}
