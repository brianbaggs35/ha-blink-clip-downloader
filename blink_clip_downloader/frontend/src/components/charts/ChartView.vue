<script setup lang="ts">
import { shallowRef, watch } from 'vue'
import Chart from 'primevue/chart'

const props = defineProps<{
  type: 'bar' | 'line' | 'doughnut'
  data: object
  options: object
  /** What the chart shows, for someone who cannot see it. */
  description: string
}>()

// PrimeVue rebuilds the chart whenever it is handed a new object, so only hand
// one over when the contents changed: the pages that use this poll the server,
// and a rebuild under the pointer would take the tooltip away each time.
const data = shallowRef(props.data)
watch(
  () => JSON.stringify(props.data),
  () => {
    data.value = props.data
  },
)
</script>

<template>
  <div class="chart-view">
    <Chart
      :type="type"
      :data="data"
      :options="options"
      class="chart-fill"
      :canvas-props="{ role: 'img', 'aria-label': description }"
    />
  </div>
</template>

<style scoped>
.chart-view {
  position: relative;
  width: 100%;
  height: 100%;
}
.chart-fill {
  position: absolute !important;
  inset: 0;
}
</style>
