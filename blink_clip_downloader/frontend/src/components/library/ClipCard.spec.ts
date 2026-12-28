import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ClipCard from './ClipCard.vue'
import type { ClipListItem } from '../../api/types'

const CLIP: ClipListItem = {
  id: 'c1',
  camera: 'front',
  file_path: '/data/clips/front.mp4',
  timestamp: '2026-01-05T10:00:00Z',
  size_bytes: 5_000_000,
  duration: 65,
  source: 'pir',
  network_id: 1,
  starred: true,
  tags: ['delivery'],
  note: '',
  downloaded_at: '2026-01-05T10:01:00Z',
  archived: false,
  archive_path: '',
  gdrive_backed_up: false,
  gdrive_file_id: '',
  gdrive_uploaded_at: '',
  notified: true,
  face_recognized: false,
}

describe('ClipCard', () => {
  it('renders camera, duration, size, tags, and star/notified badges', () => {
    const wrapper = mount(ClipCard, { props: { clip: CLIP, selected: false } })
    expect(wrapper.text()).toContain('front')
    expect(wrapper.text()).toContain('1m 5s')
    expect(wrapper.text()).toContain('pir')
    expect(wrapper.text()).toContain('delivery')
    expect(wrapper.find('.star-badge').exists()).toBe(true)
    expect(wrapper.find('.notified-badge').exists()).toBe(true)
  })

  it('shows the face badge when an enrolled member was recognized, and hides it otherwise', () => {
    const recognized: ClipListItem = { ...CLIP, face_recognized: true }
    const withFace = mount(ClipCard, { props: { clip: recognized, selected: false } })
    expect(withFace.find('.face-badge').exists()).toBe(true)

    const withoutFace = mount(ClipCard, { props: { clip: CLIP, selected: false } })
    expect(withoutFace.find('.face-badge').exists()).toBe(false)
  })

  it('marks a clip that has a note, with the note as its tooltip and description', () => {
    const noted = mount(ClipCard, { props: { clip: { ...CLIP, note: 'the courier' }, selected: false } })
    const badge = noted.find('.note-badge')
    expect(badge.attributes('title')).toBe('the courier')
    expect(badge.classes()).toContain('after-star')
    const described = noted.find('.clip-open').attributes('aria-describedby')!
    expect(noted.find(`[id="${described}"]`).text()).toBe('Note: the courier')

    const unstarred = mount(ClipCard, {
      props: { clip: { ...CLIP, note: 'the courier', starred: false }, selected: false },
    })
    expect(unstarred.find('.note-badge').classes()).not.toContain('after-star')
    expect(
      mount(ClipCard, { props: { clip: CLIP, selected: false } })
        .find('.note-badge')
        .exists(),
    ).toBe(false)
  })

  it('shows a checked checkbox and the selected class when selected', () => {
    const wrapper = mount(ClipCard, { props: { clip: CLIP, selected: true } })
    expect(wrapper.find('.clip-card').classes()).toContain('selected')
    expect((wrapper.find('.sel-check').element as HTMLInputElement).checked).toBe(true)
  })

  it('falls back to a placeholder icon when the thumbnail fails to load', async () => {
    const wrapper = mount(ClipCard, { props: { clip: CLIP, selected: false } })
    expect(wrapper.find('img').exists()).toBe(true)
    await wrapper.find('img').trigger('error')
    expect(wrapper.find('img').exists()).toBe(false)
    expect(wrapper.find('.no-thumb').exists()).toBe(true)
  })

  it('marks a clip that lives in a monthly ZIP', () => {
    const archived = mount(ClipCard, { props: { clip: { ...CLIP, archived: true }, selected: false } })
    expect(archived.find('.archived-pill').text()).toBe('Archived')
    const live = mount(ClipCard, { props: { clip: { ...CLIP, archived: false }, selected: false } })
    expect(live.find('.archived-pill').exists()).toBe(false)
  })

  it('omits the duration text, source pill, and star/notified badges when absent', () => {
    const minimal: ClipListItem = { ...CLIP, duration: 0, source: '', starred: false, notified: false, tags: [] }
    const wrapper = mount(ClipCard, { props: { clip: minimal, selected: false } })
    expect(wrapper.find('.src-pill').exists()).toBe(false)
    expect(wrapper.find('.star-badge').exists()).toBe(false)
    expect(wrapper.find('.notified-badge').exists()).toBe(false)
    expect(wrapper.find('.clip-meta').text()).not.toContain('⏱')
  })

  it('shows duration as text in the meta row alongside camera/date/size', () => {
    const wrapper = mount(ClipCard, { props: { clip: CLIP, selected: false } })
    const meta = wrapper.find('.clip-meta').text()
    expect(meta).toContain('⏱')
    expect(meta).toContain('1m 5s')
  })

  it('emits click', async () => {
    const wrapper = mount(ClipCard, { props: { clip: CLIP, selected: false } })
    await wrapper.find('.clip-open').trigger('click')
    expect(wrapper.emitted('click')).toHaveLength(1)
  })

  it('clicking the checkbox emits check but not click', async () => {
    const wrapper = mount(ClipCard, { props: { clip: CLIP, selected: false } })
    await wrapper.find('.sel-check').trigger('click')
    expect(wrapper.emitted('check')).toHaveLength(1)
    expect(wrapper.emitted('click')).toBeUndefined()
  })

  it('the selection checkbox is a real, labeled, keyboard-operable checkbox', () => {
    const wrapper = mount(ClipCard, { props: { clip: CLIP, selected: false } })
    const checkbox = wrapper.find('.sel-check')
    expect(checkbox.element.tagName).toBe('INPUT')
    expect(checkbox.attributes('type')).toBe('checkbox')
    expect(checkbox.attributes('aria-label')).toBeTruthy()
  })

  it('defaults to showing the selection checkbox when selectable is omitted', () => {
    const wrapper = mount(ClipCard, { props: { clip: CLIP, selected: false } })
    expect(wrapper.find('.sel-check').exists()).toBe(true)
  })

  it('hides the selection checkbox when selectable is false, e.g. in a read-only clip grid', () => {
    const wrapper = mount(ClipCard, { props: { clip: CLIP, selected: false, selectable: false } })
    expect(wrapper.find('.sel-check').exists()).toBe(false)
  })

  it('opens through a real button, not a div that only answers a pointer', async () => {
    // The card is the Library's primary control and used to be reachable
    // only with a pointer: no tab stop, no key handler, nothing announced.
    // It is a <button> now, so focus order, Enter/Space and the accessible
    // name are the browser's job rather than hand-rolled — which is why
    // this asserts the element and its name here and leaves actually
    // pressing the keys to library-modal.spec.ts, in a real browser.
    const wrapper = mount(ClipCard, { props: { clip: CLIP, selected: false } })
    const opener = wrapper.find('.clip-open')
    expect(opener.element.tagName).toBe('BUTTON')
    expect(opener.attributes('type')).toBe('button')
    expect(opener.attributes('aria-label')).toBe('Open the clip from front')

    // And the checkbox is outside it: a control nested inside a button is
    // invalid, which is what forced this shape in the first place.
    expect(wrapper.find('.clip-open .sel-check').exists()).toBe(false)
    expect(wrapper.find('.sel-check').exists()).toBe(true)
  })

  it('shows what a search matched as text, marking the words and never as HTML', () => {
    const found: ClipListItem = {
      ...CLIP,
      search_snippet: [
        { text: 'A <img src=x onerror=alert(1)> courier leaves a ', hit: false },
        { text: 'package', hit: true },
        { text: ' <b>here</b>', hit: false },
      ],
    }
    const wrapper = mount(ClipCard, { props: { clip: found, selected: false } })
    const snippet = wrapper.find('.clip-snippet')
    expect(snippet.element.textContent).toBe('A <img src=x onerror=alert(1)> courier leaves a package <b>here</b>')
    expect(snippet.findAll('mark').map((m) => m.text())).toEqual(['package'])
    expect(snippet.find('img').exists()).toBe(false)
    expect(snippet.find('b').exists()).toBe(false)
    expect(wrapper.find('.clip-open').attributes('aria-describedby')).toBe(snippet.attributes('id'))
  })

  it('shows no snippet outside a search, or when there is nothing to quote', () => {
    for (const clip of [CLIP, { ...CLIP, search_snippet: [] }]) {
      const wrapper = mount(ClipCard, { props: { clip, selected: false } })
      expect(wrapper.find('.clip-snippet').exists()).toBe(false)
      expect(wrapper.find('.clip-open').attributes('aria-describedby')).toBeUndefined()
    }
  })
})
