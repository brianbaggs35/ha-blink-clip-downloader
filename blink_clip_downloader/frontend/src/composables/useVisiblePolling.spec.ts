import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import { createVisiblePoll, useVisiblePolling, type VisiblePoll } from './useVisiblePolling'

let hidden = false

/** Hides or shows the page the way a browser does: the flag, then the event. */
function setHidden(value: boolean) {
  hidden = value
  document.dispatchEvent(new Event('visibilitychange'))
}

describe('createVisiblePoll', () => {
  let poll: VisiblePoll | undefined

  beforeEach(() => {
    vi.useFakeTimers()
    hidden = false
    vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden)
  })
  afterEach(() => {
    poll?.dispose()
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('runs once per interval, starting one interval from now', () => {
    const run = vi.fn()
    poll = createVisiblePoll(run, 1000)
    poll.start()
    expect(run).not.toHaveBeenCalled()
    vi.advanceTimersByTime(3000)
    expect(run).toHaveBeenCalledTimes(3)
  })

  it('does not run while the page is hidden, and runs at once when it is shown', () => {
    const run = vi.fn()
    poll = createVisiblePoll(run, 1000)
    poll.start()
    setHidden(true)
    vi.advanceTimersByTime(10_000)
    expect(run).not.toHaveBeenCalled()

    setHidden(false)
    expect(run).toHaveBeenCalledTimes(1)
    // The next run is a whole interval after that one.
    vi.advanceTimersByTime(999)
    expect(run).toHaveBeenCalledTimes(1)
    vi.advanceTimersByTime(1)
    expect(run).toHaveBeenCalledTimes(2)
  })

  it('adds no run when the page was hidden for less than an interval', () => {
    const run = vi.fn()
    poll = createVisiblePoll(run, 1000)
    poll.start()
    setHidden(true)
    vi.advanceTimersByTime(500)
    setHidden(false)
    expect(run).not.toHaveBeenCalled()
    vi.advanceTimersByTime(500)
    expect(run).toHaveBeenCalledTimes(1)
  })

  it('keeps running while hidden for as long as it is still needed', () => {
    const run = vi.fn()
    let needed = true
    poll = createVisiblePoll(run, 1000, { whileHidden: () => needed })
    poll.start()
    setHidden(true)
    vi.advanceTimersByTime(2000)
    expect(run).toHaveBeenCalledTimes(2)

    needed = false
    vi.advanceTimersByTime(2000)
    expect(run).toHaveBeenCalledTimes(2)
  })

  it('reads the interval again each time it starts', () => {
    const run = vi.fn()
    let interval = 1000
    poll = createVisiblePoll(run, () => interval)
    poll.start()
    interval = 5000
    poll.start()
    vi.advanceTimersByTime(4999)
    expect(run).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(run).toHaveBeenCalledTimes(1)
  })

  it('stops, and no longer listens, until started again', () => {
    const run = vi.fn()
    poll = createVisiblePoll(run, 1000)
    poll.start()
    setHidden(true)
    vi.advanceTimersByTime(1000)
    poll.stop()
    setHidden(false)
    vi.advanceTimersByTime(5000)
    expect(run).not.toHaveBeenCalled()

    poll.start()
    vi.advanceTimersByTime(1000)
    expect(run).toHaveBeenCalledTimes(1)
  })

  it('cannot be started again once disposed', () => {
    const run = vi.fn()
    poll = createVisiblePoll(run, 1000)
    poll.dispose()
    poll.start()
    vi.advanceTimersByTime(5000)
    expect(run).not.toHaveBeenCalled()
  })

  it('ends with the component that uses it', () => {
    const run = vi.fn()
    const wrapper = mount(
      defineComponent({
        setup() {
          poll = useVisiblePolling(run, 1000)
          poll.start()
          return () => h('div')
        },
      }),
    )
    vi.advanceTimersByTime(1000)
    wrapper.unmount()
    // A request still in flight at unmount must not bring the poll back.
    poll!.start()
    vi.advanceTimersByTime(5000)
    expect(run).toHaveBeenCalledTimes(1)
  })
})
