import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import BatteryStatusStrip from './BatteryStatusStrip.vue'
import type { BatteryStatus } from '../../api/types'

const READINGS: BatteryStatus[] = [
  {
    camera: 'Front Door',
    battery_state: 'ok',
    battery_level: 3,
    battery_voltage: 165,
    recorded_at: '2026-01-05T08:00:00Z',
    temperature_c: 21.5,
    temperature_f: 70.7,
  },
  {
    camera: 'Backyard',
    battery_state: 'low',
    battery_level: 0,
    battery_voltage: 105,
    recorded_at: '2026-01-05T09:00:00Z',
    temperature_c: -5,
    temperature_f: 23,
  },
  {
    camera: 'Garage',
    battery_state: 'ok',
    battery_level: 3,
    battery_voltage: null,
    recorded_at: '2026-01-05T09:00:00Z',
    temperature_c: null,
    temperature_f: null,
  },
]

describe('BatteryStatusStrip', () => {
  it('renders one tile per reading', () => {
    const wrapper = mount(BatteryStatusStrip, { props: { readings: READINGS } })
    expect(wrapper.findAll('.battery-tile')).toHaveLength(3)
  })

  it('marks a low reading with the low class and label', () => {
    const wrapper = mount(BatteryStatusStrip, { props: { readings: READINGS } })
    const tiles = wrapper.findAll('.battery-tile')
    const back = tiles.find((t) => t.text().includes('Backyard'))!
    expect(back.classes()).toContain('low')
    expect(back.text()).toContain('Low')
  })

  it('does not mark a normal reading as low', () => {
    const wrapper = mount(BatteryStatusStrip, { props: { readings: READINGS } })
    const tiles = wrapper.findAll('.battery-tile')
    const front = tiles.find((t) => t.text().includes('Front Door'))!
    expect(front.classes()).not.toContain('low')
    expect(front.text()).toContain('Normal')
  })

  it('shows voltage as supplementary text when present', () => {
    const wrapper = mount(BatteryStatusStrip, { props: { readings: READINGS } })
    const front = wrapper.findAll('.battery-tile').find((t) => t.text().includes('Front Door'))!
    expect(front.text()).toContain('1.65V')
  })

  it('never shows battery_level as a fabricated percentage', () => {
    const wrapper = mount(BatteryStatusStrip, { props: { readings: READINGS } })
    expect(wrapper.text()).not.toContain('%')
  })

  it('omits voltage text when not reported', () => {
    const wrapper = mount(BatteryStatusStrip, { props: { readings: READINGS } })
    const garage = wrapper.findAll('.battery-tile').find((t) => t.text().includes('Garage'))!
    expect(garage.text()).not.toContain('·')
  })

  it('shows the temperature in Celsius with the Fahrenheit reading as its tooltip', () => {
    const wrapper = mount(BatteryStatusStrip, { props: { readings: READINGS } })
    const front = wrapper.findAll('.battery-tile').find((t) => t.text().includes('Front Door'))!
    const temp = front.find('.battery-tile-temp')
    expect(temp.text()).toBe('21.5°C')
    expect(temp.attributes('title')).toBe('70.7°F')
  })

  it('shows a below-freezing temperature', () => {
    const wrapper = mount(BatteryStatusStrip, { props: { readings: READINGS } })
    const back = wrapper.findAll('.battery-tile').find((t) => t.text().includes('Backyard'))!
    expect(back.find('.battery-tile-temp').text()).toBe('-5.0°C')
  })

  it('omits the temperature when the camera reports none', () => {
    const wrapper = mount(BatteryStatusStrip, { props: { readings: READINGS } })
    const garage = wrapper.findAll('.battery-tile').find((t) => t.text().includes('Garage'))!
    expect(garage.find('.battery-tile-temp').exists()).toBe(false)
  })

  it('leaves the tooltip off when only the Celsius figure is known', () => {
    const wrapper = mount(BatteryStatusStrip, {
      props: { readings: [{ ...READINGS[0], temperature_f: null }] },
    })
    expect(wrapper.find('.battery-tile-temp').attributes('title')).toBeUndefined()
  })

  it('emits select-camera with the clicked camera name', async () => {
    const wrapper = mount(BatteryStatusStrip, { props: { readings: READINGS } })
    const back = wrapper.findAll('.battery-tile').find((t) => t.text().includes('Backyard'))!
    await back.trigger('click')
    expect(wrapper.emitted('select-camera')).toEqual([['Backyard']])
  })

  it('renders nothing when there are no readings', () => {
    const wrapper = mount(BatteryStatusStrip, { props: { readings: [] } })
    expect(wrapper.findAll('.battery-tile')).toHaveLength(0)
  })
})
