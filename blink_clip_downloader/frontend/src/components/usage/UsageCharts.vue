<script setup lang="ts">
import { computed } from 'vue'
import Card from 'primevue/card'
import { fmtCost, fmtNum } from '../../api/constants'
import type { AiUsage } from '../../api/types'
import { useThemeStore } from '../../stores/theme'
import ChartView from '../charts/ChartView.vue'
import { axisOptions, ringOptions } from '../charts/options'
import { chartInk, SERIES_COLORS } from '../charts/palette'
import { cameraSeries, dailySeries, dayLabel, modelShares } from './usageSeries'

const props = defineProps<{ usage: AiUsage; showTokens: boolean; showCost: boolean }>()
const theme = useThemeStore()

const labels = computed(() => (props.usage.chart_days || []).map(dayLabel))
const range = computed(() => `Last ${labels.value.length} days`)

const cameras = computed(() => cameraSeries(props.usage))
const cameraData = computed(() => ({
  labels: labels.value,
  datasets: cameras.value.map((series) => ({
    label: series.label,
    data: series.data,
    backgroundColor: series.color,
    borderColor: chartInk(theme.isDark).surface,
    borderWidth: { top: 2 },
    borderRadius: 4,
    maxBarThickness: 28,
  })),
}))
const cameraOptions = computed(() => axisOptions(theme.isDark, { stacked: true, legend: true }))
const cameraSummary = computed(() => {
  const totals = cameras.value.map((series) => `${series.label}: ${series.data.reduce((a, b) => a + b, 0)}`)
  return `Analyses per day by camera. ${range.value} in total, ${totals.join(', ')}.`
})

// Money where the models have a known price, tokens otherwise.
const measure = computed(() => (props.showCost ? 'cost' : 'tokens'))
const format = computed(() => (props.showCost ? fmtCost : fmtNum))

const shares = computed(() => modelShares(props.usage, measure.value))
const shareTotal = computed(() => shares.value.reduce((sum, share) => sum + share.value, 0))
const shareData = computed(() => ({
  labels: shares.value.map((share) => share.label),
  datasets: [
    {
      data: shares.value.map((share) => share.value),
      backgroundColor: shares.value.map((share) => share.color),
      borderColor: chartInk(theme.isDark).surface,
      borderWidth: 3,
    },
  ],
}))
const shareOptions = computed(() => ringOptions(format.value))
const shareSummary = computed(() =>
  shares.value.map((share) => `${share.label}: ${format.value(share.value)}`).join(', '),
)

const daily = computed(() => dailySeries(props.usage, props.showCost ? 'cost' : 'tokens_total'))
const dailyTitle = computed(() => (props.showCost ? 'AI cost per day' : 'Tokens per day'))
const dailyData = computed(() => ({
  labels: labels.value,
  datasets: [
    {
      label: dailyTitle.value,
      data: daily.value,
      borderColor: SERIES_COLORS[0],
      backgroundColor: `${SERIES_COLORS[0]}2e`,
      fill: true,
      // Smoothed without ever dipping under a day's real figure.
      cubicInterpolationMode: 'monotone' as const,
      borderWidth: 2,
      pointRadius: 0,
      pointHoverRadius: 4,
    },
  ],
}))
// An axis mark is shorter than a figure: two decimals unless the sums are tiny.
function axisMoney(value: number): string {
  if (value === 0) return '$0'
  const places = value < 0.01 ? 4 : 2
  return `$${value.toFixed(places)}`
}
const dailyOptions = computed(() => axisOptions(theme.isDark, { format: props.showCost ? axisMoney : fmtNum }))
const dailySummary = computed(
  () => `${dailyTitle.value}. ${range.value}: ${format.value(daily.value.reduce((a, b) => a + b, 0))} in total.`,
)
</script>

<template>
  <div class="usage-charts">
    <div class="usage-charts-grid">
      <Card class="usage-chart usage-chart-wide" data-testid="usage-chart-cameras">
        <template #title>
          <h3>
            Analyses per day, by camera <span class="usage-chart-note">{{ range }}</span>
          </h3>
        </template>
        <template #content>
          <div v-if="cameras.length" class="usage-chart-area">
            <ChartView type="bar" :data="cameraData" :options="cameraOptions" :description="cameraSummary" />
          </div>
          <p v-else class="usage-chart-empty">No analyses in this time.</p>
        </template>
      </Card>

      <Card v-if="showTokens || showCost" class="usage-chart" data-testid="usage-chart-models">
        <template #title>
          <h3>{{ showCost ? 'Where the money goes' : 'Tokens by model' }}</h3>
        </template>
        <template #content>
          <template v-if="shares.length">
            <div class="usage-chart-ring">
              <ChartView type="doughnut" :data="shareData" :options="shareOptions" :description="shareSummary" />
              <div class="usage-chart-total">
                <b>{{ format(shareTotal) }}</b>
                <span>in total</span>
              </div>
            </div>
            <ul class="usage-chart-legend">
              <li v-for="share in shares" :key="share.label">
                <i :style="{ background: share.color }" />
                <span>{{ share.label }}</span>
                <b>{{ format(share.value) }}</b>
              </li>
            </ul>
          </template>
          <p v-else class="usage-chart-empty">Nothing has been used yet.</p>
        </template>
      </Card>

      <Card v-if="showTokens || showCost" class="usage-chart usage-chart-full" data-testid="usage-chart-daily">
        <template #title>
          <h3>
            {{ dailyTitle }} <span class="usage-chart-note">{{ range }}</span>
          </h3>
        </template>
        <template #content>
          <div class="usage-chart-area usage-chart-short">
            <ChartView type="line" :data="dailyData" :options="dailyOptions" :description="dailySummary" />
          </div>
        </template>
      </Card>
    </div>
  </div>
</template>

<style scoped>
/* The room for two columns depends on the sidebar as much as on the window,
   so the columns follow the width of this box. */
.usage-charts {
  container-type: inline-size;
  margin-bottom: 1.2rem;
}
.usage-charts-grid {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
  gap: 1.1rem;
}
.usage-chart {
  min-width: 0;
}
.usage-chart-full {
  grid-column: 1 / -1;
}
.usage-chart h3 {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 0.25rem 0.75rem;
  margin: 0;
  font: inherit;
  color: inherit;
}
.usage-chart-note {
  color: var(--muted);
  font-size: 0.78rem;
  font-weight: 500;
}
.usage-chart-area {
  height: 220px;
}
.usage-chart-short {
  height: 160px;
}
.usage-chart-ring {
  position: relative;
  height: 160px;
}
.usage-chart-total {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  pointer-events: none;
}
.usage-chart-total b {
  font-size: 1.15rem;
}
.usage-chart-total span {
  color: var(--muted);
  font-size: 0.72rem;
}
.usage-chart-legend {
  list-style: none;
  margin: 0.75rem 0 0;
  padding: 0;
  font-size: 0.82rem;
}
.usage-chart-legend li {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  padding: 0.15rem 0;
}
.usage-chart-legend i {
  width: 9px;
  height: 9px;
  flex: none;
  border-radius: 50%;
}
.usage-chart-legend span {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}
.usage-chart-empty {
  color: var(--muted);
  text-align: center;
  padding: 2rem 0;
}
@container (max-width: 760px) {
  .usage-charts-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
