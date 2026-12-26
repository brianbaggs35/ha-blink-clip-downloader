import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import ChartView from './ChartView.vue'
import { axisOptions, ringOptions } from './options'
import { chartInk } from './palette'

describe('ChartView', () => {
  const data = { labels: ['a'], datasets: [{ data: [1] }] }

  it('draws the chart as an image with a description', () => {
    const wrapper = mount(ChartView, { props: { type: 'bar', data, options: {}, description: 'One bar' } })
    const canvas = wrapper.find('canvas')
    expect(canvas.attributes('role')).toBe('img')
    expect(canvas.attributes('aria-label')).toBe('One bar')
  })

  // chart.js is rebuilt for every new data object, which a poll would make flicker.
  it('keeps the same data object until something in it changes', async () => {
    const wrapper = mount(ChartView, { props: { type: 'bar', data, options: {}, description: 'x' } })
    const chart = wrapper.findComponent({ name: 'ChartStub' })
    const first = chart.props('data')
    await wrapper.setProps({ data: JSON.parse(JSON.stringify(data)) })
    expect(chart.props('data')).toBe(first)
    await wrapper.setProps({ data: { labels: ['a'], datasets: [{ data: [2] }] } })
    expect(chart.props('data')).not.toBe(first)
  })
})

describe('chart options', () => {
  it('writes the axis and tooltip figures with the given format', () => {
    const options = axisOptions(true, { format: (value) => `$${value}`, stacked: true, legend: true })
    expect(options.scales.y.ticks.callback(2)).toBe('$2')
    const context = { dataset: { label: 'Cost' }, parsed: { y: 3 } }
    expect(options.plugins.tooltip.callbacks.label(context)).toBe('Cost: $3')
    expect(options.scales.x.stacked).toBe(true)
    expect(options.plugins.legend.display).toBe(true)
  })

  it('formats plain numbers by default', () => {
    const options = axisOptions(false)
    expect(options.scales.y.ticks.callback(4)).toBe('4')
    expect(options.scales.y.grid.color).toBe(chartInk(false).grid)
  })

  // The tooltip's title is already the slice's name.
  it('writes the ring slice figure with the given format', () => {
    const options = ringOptions((value) => `${value} tokens`)
    expect(options.plugins.tooltip.callbacks.label({ parsed: 5 })).toBe('5 tokens')
  })
})
