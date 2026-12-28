import { onUnmounted } from 'vue'

export interface VisiblePoll {
  /** Starts polling, or restarts it with the current interval. The first run is one interval away. */
  start: () => void
  stop: () => void
  /** Stops for good: a `start()` from a request that was still in flight does nothing. */
  dispose: () => void
}

export interface VisiblePollOptions {
  /** True while the poll is still needed with the page hidden, e.g. to raise a browser notification. */
  whileHidden?: () => boolean
}

/** An interval that skips its runs while the page is hidden (a background tab,
 *  a minimised window, the Home Assistant app in the background) and runs once
 *  as soon as the page is shown again, if it skipped any. */
export function createVisiblePoll(
  run: () => unknown,
  intervalMs: number | (() => number),
  options: VisiblePollOptions = {},
): VisiblePoll {
  let timer: ReturnType<typeof setInterval> | undefined
  let skipped = false
  let disposed = false

  function tick() {
    if (document.hidden && !options.whileHidden?.()) {
      skipped = true
      return
    }
    void run()
  }

  function arm() {
    timer = setInterval(tick, typeof intervalMs === 'function' ? intervalMs() : intervalMs)
  }

  function onVisibilityChange() {
    if (document.hidden || !skipped) return
    skipped = false
    clearInterval(timer)
    arm()
    void run()
  }

  function stop() {
    clearInterval(timer)
    timer = undefined
    skipped = false
    document.removeEventListener('visibilitychange', onVisibilityChange)
  }

  function start() {
    stop()
    if (disposed) return
    document.addEventListener('visibilitychange', onVisibilityChange)
    arm()
  }

  function dispose() {
    disposed = true
    stop()
  }

  return { start, stop, dispose }
}

/** `createVisiblePoll` for a component: the poll ends when the component does. */
export function useVisiblePolling(
  run: () => unknown,
  intervalMs: number | (() => number),
  options: VisiblePollOptions = {},
): VisiblePoll {
  const poll = createVisiblePoll(run, intervalMs, options)
  onUnmounted(poll.dispose)
  return poll
}
