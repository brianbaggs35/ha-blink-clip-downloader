/** Which look (light or dark) surrounds the app: Home Assistant's when the
 *  app is shown inside it, otherwise the phone's or computer's own.
 *
 *  Under ingress the app is a frame of Home Assistant's own origin, so the
 *  page around it can be read. Home Assistant tells a frame nothing about its
 *  theme, but it paints its chosen background onto its `<html>` element every
 *  time a theme is applied, and how light that colour is says which look the
 *  person is seeing, custom themes included. */

const DARK_QUERY = '(prefers-color-scheme: dark)'

/** Home Assistant's document, or null when the app is not inside it. Older
 *  versions put one more frame between the two, so every level is tried. */
function homeAssistantDocument(): Document | null {
  try {
    let frame: Window = window
    while (frame.parent !== frame) {
      frame = frame.parent
      if (frame.document.querySelector('home-assistant')) return frame.document
    }
  } catch {
    // A frame from another origin, such as a dashboard card that points at
    // the add-on's own port: nothing about it can be read.
  }
  return null
}

/** Whether a computed colour is dark, or null when it is see-through or not
 *  written as rgb. */
function isDarkColour(colour: string): boolean | null {
  const match = /^rgba?\((\d+), (\d+), (\d+)(?:, ([\d.]+))?\)$/.exec(colour)
  if (!match || match[4] === '0') return null
  const [red, green, blue] = [match[1], match[2], match[3]].map(Number)
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue < 128
}

function homeAssistantIsDark(): boolean | null {
  const host = homeAssistantDocument()
  const view = host?.defaultView
  if (!host || !view) return null
  const painted = isDarkColour(view.getComputedStyle(host.documentElement).backgroundColor)
  if (painted !== null) return painted
  const scheme = host.querySelector('meta[name="color-scheme"]')?.getAttribute('content')
  if (scheme === 'dark') return true
  return scheme === 'light' ? false : null
}

export function surroundingsAreDark(): boolean {
  return homeAssistantIsDark() ?? window.matchMedia(DARK_QUERY).matches
}

/** Calls `onChange` whenever the answer above may have changed. Returns what
 *  stops the watching; a frame that is removed stops it by itself, so Home
 *  Assistant is not left holding on to a page that is gone. */
export function watchSurroundings(onChange: () => void): () => void {
  const media = window.matchMedia(DARK_QUERY)
  media.addEventListener('change', onChange)

  const host = homeAssistantDocument()
  const observer = host ? new MutationObserver(onChange) : null
  if (host) observer?.observe(host.documentElement, { attributes: true, attributeFilter: ['style'] })

  const stop = () => {
    media.removeEventListener('change', onChange)
    observer?.disconnect()
    window.removeEventListener('pagehide', onPageHide)
  }
  // A page kept for the Back button comes back as it was, watching included.
  const onPageHide = (event: PageTransitionEvent) => {
    if (!event.persisted) stop()
  }
  window.addEventListener('pagehide', onPageHide)
  return stop
}
