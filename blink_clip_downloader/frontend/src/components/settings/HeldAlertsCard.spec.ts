import { beforeEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import HeldAlertsCard from './HeldAlertsCard.vue'
import { useClipViewerStore } from '../../stores/clipViewer'
import type { HeldAlert } from '../../api/types'

const HELD: HeldAlert[] = [
  { at: '2026-12-26T02:00:00+00:00', camera: 'Porch', clip_id: 'c2', reason: 'quiet_hours', severity: 'suspicious' },
  { at: '2026-12-26T01:00:00+00:00', camera: 'Garage', clip_id: 'c1', reason: 'someone_home', severity: '' },
  {
    at: '2026-12-26T00:00:00+00:00',
    camera: 'Yard',
    clip_id: 'c0',
    reason: 'later' as HeldAlert['reason'],
    severity: '',
  },
]

describe('HeldAlertsCard', () => {
  beforeEach(() => setActivePinia(createPinia()))

  it('says when nothing was held', () => {
    const wrapper = mount(HeldAlertsCard, { props: { held: [] } })

    expect(wrapper.text()).toContain('No alert has been held back.')
  })

  it('lists why each was held and opens its clip', async () => {
    const wrapper = mount(HeldAlertsCard, { props: { held: HELD } })
    const rows = wrapper.findAll('li')

    expect(rows[0].text()).toContain('quiet hours')
    expect(rows[0].text()).toContain('suspicious')
    expect(rows[1].text()).toContain('someone was home')
    expect(rows[2].text()).toContain('later')

    await rows[1].get('button').trigger('click')
    expect(useClipViewerStore().clipId).toBe('c1')
  })
})
