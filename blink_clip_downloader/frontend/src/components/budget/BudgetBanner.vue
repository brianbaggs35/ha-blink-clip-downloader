<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import Message from 'primevue/message'
import { getAiBudget } from '../../api/budget'
import { fmtUsd } from '../../api/constants'
import type { AiBudget } from '../../api/types'

/** Says, on the AI and Status tabs, that the monthly budget has paused paid
 *  analysis. Renders nothing otherwise. */
const budget = ref<AiBudget | null>(null)

const shown = computed(() => (budget.value?.paused || budget.value?.escalation_paused ? budget.value : null))

async function load() {
  try {
    budget.value = await getAiBudget()
  } catch {
    // Keeps the last known answer; the next poll asks again.
  }
}

let pollTimer: ReturnType<typeof setInterval>
onMounted(() => {
  void load()
  pollTimer = setInterval(load, 30_000)
})
onUnmounted(() => clearInterval(pollTimer))
</script>

<template>
  <Message v-if="shown" severity="warn" :closable="false" data-testid="budget-banner" style="margin-bottom: 1rem">
    <strong>{{ shown.paused ? 'Automatic AI analysis is paused.' : 'The second AI model is paused.' }}</strong>
    This month's budget of {{ fmtUsd(shown.monthly_usd) }} is used up.
    <template v-if="shown.paused">
      {{ shown.waiting }} clip(s) are waiting to be analyzed; none has been marked clear.
    </template>
    <template v-else>Clips are still analyzed by the first model.</template>
    It resumes on {{ shown.resets_on }}, or when you raise the budget on the AI Usage tab.
  </Message>
</template>
