import { beforeEach, describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import type { AiUsage } from '../../api/types'
import { useThemeStore } from '../../stores/theme'
import { chartInk } from '../charts/palette'
import UsageCharts from './UsageCharts.vue'

const full = {
  chart_days: ['2026-01-04', '2026-01-05'],
  daily_cameras: [{ day: '2026-01-05', camera: 'Porch', analyses: 3 }],
  daily: [{ day: '2026-01-05', analyses: 3, tokens_prompt: 300, tokens_completion: 150, tokens_total: 450, cost: 0.5 }],
  by_model: [{ model: 'gpt', analyses: 3, tokens_prompt: 300, tokens_completion: 150, escalated: false, cost: 0.5 }],
} as unknown as AiUsage

function render(usage: AiUsage, showTokens = true, showCost = true) {
  return mount(UsageCharts, { props: { usage, showTokens, showCost } })
}

type Wrapper = ReturnType<typeof render>
const charts = (wrapper: Wrapper) => wrapper.findAllComponents({ name: 'ChartStub' })

describe('UsageCharts', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
  })

  it('draws the camera, model and daily cost charts with their figures written out', () => {
    const wrapper = render(full)
    const [cameras, ring, daily] = charts(wrapper)
    expect(cameras.props('data')!.labels).toEqual(['Jan 4', 'Jan 5'])
    expect(cameras.props('data')!.datasets[0]).toMatchObject({ label: 'Porch', data: [0, 3] })
    expect(cameras.props('canvasProps')!['aria-label']).toBe(
      'Analyses per day by camera. Last 2 days in total, Porch: 3.',
    )
    expect(ring.props('canvasProps')!['aria-label']).toBe('gpt: $0.5000')
    expect(wrapper.find('.usage-chart-total').text()).toContain('$0.5000')
    expect(wrapper.find('.usage-chart-legend').text()).toContain('gpt')
    expect(wrapper.text()).toContain('Where the money goes')
    expect(daily.props('data')!.datasets[0]).toMatchObject({ label: 'AI cost per day', data: [0, 0.5] })
    expect(daily.props('canvasProps')!['aria-label']).toContain('$0.5000 in total')
    const tick = daily.props('options')!.scales.y.ticks.callback
    expect([tick(0), tick(0.005), tick(1.5)]).toEqual(['$0', '$0.0050', '$1.50'])
  })

  it('counts tokens instead when the models have no known price', () => {
    const wrapper = render(full, true, false)
    expect(wrapper.text()).toContain('Tokens by model')
    expect(wrapper.text()).toContain('Tokens per day')
    expect(charts(wrapper)[2].props('data')!.datasets[0].data).toEqual([0, 450])
    expect(charts(wrapper)[2].props('options')!.scales.y.ticks.callback(1500)).toBe('1.5K')
  })

  it('shows only the camera chart for a provider that reports no tokens', () => {
    const wrapper = render(full, false, false)
    expect(charts(wrapper)).toHaveLength(1)
    expect(wrapper.find('[data-testid="usage-chart-models"]').exists()).toBe(false)
  })

  it('says so when there is nothing to draw', () => {
    const wrapper = render({ ...full, daily_cameras: [], by_model: [] } as unknown as AiUsage)
    expect(wrapper.text()).toContain('No analyses in this time.')
    expect(wrapper.text()).toContain('Nothing has been used yet.')
  })

  it('follows the theme', async () => {
    const theme = useThemeStore()
    const wrapper = render(full)
    const before = theme.isDark
    theme.toggle()
    await wrapper.vm.$nextTick()
    expect(theme.isDark).toBe(!before)
    expect(charts(wrapper)[0].props('options')!.scales.x.ticks.color).toBe(chartInk(theme.isDark).text)
  })
})
