import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import Button from 'primevue/button'
import IncidentList from './IncidentList.vue'
import LoadingIndicator from '../layout/LoadingIndicator.vue'
import { useClipViewerStore } from '../../stores/clipViewer'
import { useRefreshStore } from '../../stores/refresh'
import { useToastStore } from '../../stores/toast'
import type { Incident, IncidentClip, IncidentsResponse } from '../../api/types'

function incidentClip(id: string, overrides: Partial<IncidentClip> = {}): IncidentClip {
  return {
    clip_id: id,
    camera: 'Drive',
    timestamp: '2026-12-26T14:02:00+00:00',
    duration: 10,
    summary: `Summary of ${id}`,
    severity: 'suspicious',
    risk_score: 60,
    ...overrides,
  }
}

function incident(clips: IncidentClip[], overrides: Partial<Incident> = {}): Incident {
  return {
    id: clips[0]!.clip_id,
    started_at: clips[0]!.timestamp,
    ended_at: clips.at(-1)!.timestamp,
    cameras: [...new Set(clips.map((clip) => clip.camera))],
    severity: 'suspicious',
    risk_score: 60,
    clips,
    ...overrides,
  }
}

function response(incidents: Incident[], extra: Partial<IncidentsResponse> = {}): IncidentsResponse {
  return { incidents, total: incidents.length, truncated: false, ...extra }
}

/** Answers each request with the next of *answers*, repeating the last. */
function stubFetch(...answers: (IncidentsResponse | 'fail' | Promise<Response>)[]) {
  const fetch = vi.fn<typeof globalThis.fetch>(() => {
    const next = answers.length > 1 ? answers.shift()! : answers[0]!
    if (next instanceof Promise) return next
    if (next === 'fail') return Promise.resolve(new Response('no', { status: 500 }))
    return Promise.resolve(new Response(JSON.stringify(next)))
  })
  vi.stubGlobal('fetch', fetch)
  return fetch
}

const NO_FILTERS = { camera: null, severity: null, period: null }

async function open(props: Record<string, string | null> = NO_FILTERS) {
  const wrapper = mount(IncidentList, { props: props as unknown as typeof NO_FILTERS })
  await flushPromises()
  return wrapper
}

function button(wrapper: Awaited<ReturnType<typeof open>>, label: string) {
  return wrapper.findAllComponents(Button).find((b) => b.text() === label)!
}

describe('IncidentList', () => {
  beforeEach(() => setActivePinia(createPinia()))
  afterEach(() => vi.unstubAllGlobals())

  it('shows each incident with its cameras, severity and clips in order', async () => {
    stubFetch(
      response([
        incident([
          incidentClip('c1'),
          incidentClip('c2', { camera: 'Porch', timestamp: '2026-12-26T14:05:00+00:00', summary: null }),
        ]),
        incident([incidentClip('c3')], { severity: '' }),
      ]),
    )
    const wrapper = await open()

    const [first, second] = wrapper.findAll('article')
    expect(first!.text()).toContain('2 clips from Drive, Porch')
    expect(first!.text()).toContain('Suspicious')
    expect(first!.text()).toContain('Summary of c1')
    expect(first!.findAll('.incident-clip')).toHaveLength(2)
    expect(first!.get('h3').text()).toContain(' to ')
    expect(second!.text()).toContain('1 clip from Drive')
    expect(second!.find('.p-tag').exists()).toBe(false)
    expect(second!.get('h3').text()).not.toContain(' to ')
  })

  it('plays an incident in order, or opens one of its clips', async () => {
    stubFetch(response([incident([incidentClip('c1'), incidentClip('c2')]), incident([incidentClip('c3')])]))
    const wrapper = await open()
    const viewer = useClipViewerStore()

    await button(wrapper, 'Play in order').trigger('click')
    expect([viewer.clipId, viewer.playlist, viewer.playThrough]).toEqual(['c1', ['c1', 'c2'], true])

    await wrapper.findAll('.incident-clip')[1]!.trigger('click')
    expect([viewer.clipId, viewer.playThrough]).toEqual(['c2', false])

    await button(wrapper, 'View clip').trigger('click')
    expect([viewer.clipId, viewer.playlist, viewer.playThrough]).toEqual(['c3', ['c3'], false])
  })

  it('shows the first clips of a long incident until asked for the rest', async () => {
    const clips = Array.from({ length: 8 }, (_, n) => incidentClip(`c${n}`))
    stubFetch(response([incident(clips)]))
    const wrapper = await open()
    expect(wrapper.findAll('.incident-clip')).toHaveLength(5)

    await button(wrapper, 'Show all 8 clips').trigger('click')
    expect(wrapper.findAll('.incident-clip')).toHaveLength(8)

    await button(wrapper, 'Show fewer clips').trigger('click')
    expect(wrapper.findAll('.incident-clip')).toHaveLength(5)
  })

  it('leaves out a thumbnail that will not load', async () => {
    stubFetch(response([incident([incidentClip('c1')])]))
    const wrapper = await open()

    await wrapper.get('.incident-clip img').trigger('error')
    expect(wrapper.find('.incident-clip img').exists()).toBe(false)
  })

  it('says when there is nothing, and when the filters hide everything', async () => {
    stubFetch(response([]))
    const empty = await open()
    expect(empty.text()).toContain('No incidents yet')

    await empty.setProps({ camera: 'Porch' })
    await flushPromises()
    expect(empty.text()).toContain('No incidents match these filters')
  })

  it('asks again with the new filters and when something changes', async () => {
    const fetch = stubFetch(response([incident([incidentClip('c1')])]))
    const wrapper = await open({ camera: 'Drive', severity: 'critical', period: 'week' })
    expect(fetch.mock.calls[0]![0]).toBe(
      '/api/security/incidents?limit=20&offset=0&camera=Drive&severity=critical&period=week',
    )

    await wrapper.setProps({ period: 'today' })
    useRefreshStore().bump()
    await flushPromises()
    expect(fetch.mock.calls.at(-1)![0]).toContain('period=today')
    expect(fetch).toHaveBeenCalledTimes(3)
    expect(wrapper.findComponent(LoadingIndicator).exists()).toBe(false)
  })

  it('offers to try again after a failed load', async () => {
    stubFetch('fail', response([incident([incidentClip('c1')])]))
    const wrapper = await open()
    expect(wrapper.text()).toContain('Failed to load the incidents')

    await button(wrapper, 'Try again').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('article')).toHaveLength(1)
  })

  it('loads more without repeating an incident, and says when older clips are left out', async () => {
    const one = incident([incidentClip('c1')])
    const fetch = stubFetch(
      response([one], { total: 2, truncated: true }),
      response([one, incident([incidentClip('c2')])], { total: 2, truncated: true }),
    )
    const wrapper = await open()
    expect(wrapper.text()).toContain('Only the newest flagged clips are grouped')

    await button(wrapper, 'Load more').trigger('click')
    await flushPromises()
    expect(fetch.mock.calls[1]![0]).toContain('offset=1')
    expect(wrapper.findAll('article')).toHaveLength(2)
    expect(button(wrapper, 'Load more')).toBeUndefined()
  })

  it('keeps what was loaded with "Load more" when something changes', async () => {
    const many = (count: number) => Array.from({ length: count }, (_, n) => incident([incidentClip(`c${n}`)]))
    const fetch = stubFetch(
      response(many(20), { total: 130 }),
      response(many(40).slice(20), { total: 130 }),
      response(many(40), { total: 130 }),
      response(many(20), { total: 130 }),
    )
    const wrapper = await open()
    await button(wrapper, 'Load more').trigger('click')
    await flushPromises()

    useRefreshStore().bump()
    await flushPromises()
    expect(fetch.mock.calls[2]![0]).toContain('limit=40&offset=0')
    expect(wrapper.findAll('article')).toHaveLength(40)

    // Other filters start again from the first page.
    await wrapper.setProps({ period: 'week' })
    await flushPromises()
    expect(fetch.mock.calls[3]![0]).toContain('limit=20&offset=0')
  })

  it('does not offer more while the list is being replaced', async () => {
    let answer: (response: Response) => void = () => {}
    stubFetch(
      response([incident([incidentClip('c1')])], { total: 2 }),
      new Promise<Response>((resolve) => (answer = resolve)),
    )
    const wrapper = await open()
    const disabled = () => button(wrapper, 'Load more').element.disabled
    expect(disabled()).toBe(false)

    await wrapper.setProps({ period: 'week' })
    expect(disabled()).toBe(true)

    answer(new Response(JSON.stringify(response([incident([incidentClip('c3')])], { total: 2 }))))
    await flushPromises()
    expect(disabled()).toBe(false)
  })

  it('says when loading more fails and keeps what is shown', async () => {
    stubFetch(response([incident([incidentClip('c1')])], { total: 2 }), 'fail')
    const show = vi.spyOn(useToastStore(), 'show')
    const wrapper = await open()

    await button(wrapper, 'Load more').trigger('click')
    await flushPromises()
    expect(show).toHaveBeenCalledWith('Failed to load more incidents', true)
    expect(wrapper.findAll('article')).toHaveLength(1)
  })

  it('ignores an answer that a newer request has overtaken', async () => {
    const answers: ((response: Response) => void)[] = []
    const later = () => new Promise<Response>((resolve) => answers.push(resolve))
    const reply = (id: string, total = 1) =>
      new Response(JSON.stringify(response([incident([incidentClip(id)])], { total })))
    stubFetch(later(), later(), later(), later(), later())
    const show = vi.spyOn(useToastStore(), 'show')
    const wrapper = await open()

    await wrapper.setProps({ period: 'today' })
    answers[1]!(reply('new', 2))
    await flushPromises()
    answers[0]!(reply('old'))
    await flushPromises()
    expect(wrapper.text()).toContain('Summary of new')
    expect(wrapper.text()).not.toContain('Summary of old')

    // A page still in flight when the filters change is dropped too.
    await button(wrapper, 'Load more').trigger('click')
    await wrapper.setProps({ period: 'week' })
    answers[3]!(reply('week'))
    await flushPromises()
    answers[2]!(reply('stale-page'))
    await flushPromises()
    expect(wrapper.text()).not.toContain('Summary of stale-page')

    await wrapper.setProps({ period: 'month' })
    await wrapper.setProps({ period: null })
    expect(show).not.toHaveBeenCalled()
  })

  it('ignores a late failure of a request that was overtaken', async () => {
    const answers: ((response: Response) => void)[] = []
    const later = () => new Promise<Response>((resolve) => answers.push(resolve))
    stubFetch(later(), later(), later(), later())
    const show = vi.spyOn(useToastStore(), 'show')
    const wrapper = await open()

    await wrapper.setProps({ period: 'today' })
    answers[1]!(new Response(JSON.stringify(response([incident([incidentClip('c1')])], { total: 2 }))))
    await flushPromises()
    answers[0]!(new Response('no', { status: 500 }))
    await flushPromises()
    expect(wrapper.text()).not.toContain('Failed to load')

    await button(wrapper, 'Load more').trigger('click')
    await wrapper.setProps({ period: 'week' })
    answers[2]!(new Response('no', { status: 500 }))
    await flushPromises()
    expect(show).not.toHaveBeenCalled()
  })
})
