<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import Button from 'primevue/button'
import Card from 'primevue/card'
import InputNumber from 'primevue/inputnumber'
import Message from 'primevue/message'
import ProgressBar from 'primevue/progressbar'
import Select from 'primevue/select'
import Tag from 'primevue/tag'
import { getAiBudget, saveAiBudget } from '../../api/budget'
import { describeApiError } from '../../api/client'
import { fmtUsd } from '../../api/constants'
import type { AiBudget, AiBudgetAtLimit } from '../../api/types'
import { useToastStore } from '../../stores/toast'

const toast = useToastStore()

const budget = ref<AiBudget | null>(null)
const amount = ref(0)
const atLimit = ref<AiBudgetAtLimit>('warn')
// The poll must not put the saved values back over an edit in progress.
const edited = ref(false)
const saving = ref(false)

const AT_LIMIT_OPTIONS: { label: string; value: AiBudgetAtLimit }[] = [
  { label: 'Only warn me', value: 'warn' },
  { label: 'Pause automatic analysis', value: 'pause' },
]

const percent = computed(() => {
  const b = budget.value
  if (!b || b.monthly_usd <= 0) return null
  return Math.round((b.spent_usd / b.monthly_usd) * 100)
})
function severityFor(level: AiBudget['level']) {
  if (level === 'limit') return 'danger'
  return level === 'warning' ? 'warn' : 'success'
}
/** Nothing configured can be priced, so a "$0.00" would be wrong. */
const cannotBudget = computed(() => budget.value !== null && budget.value.paid && !budget.value.can_budget)

function show(result: AiBudget) {
  budget.value = result
  if (edited.value || !result.enabled) return
  amount.value = result.monthly_usd
  atLimit.value = result.at_limit
}

async function load() {
  try {
    show(await getAiBudget())
  } catch {
    // Keeps the last known figures; the next poll asks again.
  }
}

async function save() {
  saving.value = true
  try {
    const result = await saveAiBudget({ monthly_usd: amount.value || 0, at_limit: atLimit.value })
    edited.value = false
    show(result)
    toast.show('Budget saved')
  } catch (error) {
    const reason = describeApiError(error, '')
    toast.show(reason ? `Could not save the budget: ${reason}` : 'Could not save the budget', true)
  } finally {
    saving.value = false
  }
}

let pollTimer: ReturnType<typeof setInterval>
onMounted(() => {
  void load()
  pollTimer = setInterval(load, 10_000)
})
onUnmounted(() => clearInterval(pollTimer))
</script>

<template>
  <Card v-if="budget?.enabled" style="margin-bottom: 1.2rem" data-testid="budget-card">
    <template #title><h3 style="margin: 0; font: inherit; color: inherit">Monthly Budget</h3></template>
    <template #content>
      <p v-if="!budget.paid" data-testid="budget-free">
        Your AI provider runs on your own hardware, so it costs nothing per clip.
      </p>
      <Message v-else-if="cannotBudget" severity="warn" :closable="false" data-testid="budget-unpriced">
        No price is known for {{ budget.unpriced_models.join(', ') }}, so its spending cannot be counted and a budget
        cannot limit it.
      </Message>
      <template v-else>
        <div style="display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 0.5rem">
          <strong data-testid="budget-spent">
            {{ budget.month_name }}: {{ fmtUsd(budget.spent_usd)
            }}<template v-if="percent != null"> of {{ fmtUsd(budget.monthly_usd) }}</template>
            <template v-else> so far</template>
          </strong>
          <Tag v-if="percent != null" :severity="severityFor(budget.level)" :value="`${percent}%`" />
        </div>
        <ProgressBar
          v-if="percent != null"
          :value="Math.min(100, percent)"
          :show-value="false"
          style="height: 0.6rem; margin-top: 0.5rem"
          :aria-label="`${percent}% of the monthly budget used`"
        />
        <Message v-if="budget.unpriced_models.length" severity="warn" :closable="false" style="margin-top: 0.6rem">
          Spending on {{ budget.unpriced_models.join(', ') }} is not counted: no price is known for it.
        </Message>
        <Message v-if="budget.paused" severity="warn" :closable="false" style="margin-top: 0.6rem">
          Automatic analysis is paused until {{ budget.resets_on }} or until you raise the budget.
          {{ budget.waiting }} clip(s) are waiting.
        </Message>
        <Message v-else-if="budget.escalation_paused" severity="warn" :closable="false" style="margin-top: 0.6rem">
          The second (escalation) model is paused until {{ budget.resets_on }} or until you raise the budget.
        </Message>
      </template>

      <div
        v-if="budget.paid"
        style="display: flex; flex-wrap: wrap; align-items: flex-end; gap: 0.8rem; margin-top: 0.9rem"
      >
        <div style="display: flex; flex-direction: column; gap: 0.3rem">
          <label for="budget-amount">Budget per month in US dollars (0 is off)</label>
          <InputNumber
            v-model="amount"
            input-id="budget-amount"
            :min="0"
            :max="100000"
            :max-fraction-digits="2"
            mode="decimal"
            @input="edited = true"
          />
        </div>
        <div style="display: flex; flex-direction: column; gap: 0.3rem">
          <label for="budget-at-limit">When it is used up</label>
          <Select
            v-model="atLimit"
            input-id="budget-at-limit"
            aria-label="When it is used up"
            :options="AT_LIMIT_OPTIONS"
            option-label="label"
            option-value="value"
            @change="edited = true"
          />
        </div>
        <Button size="small" :disabled="saving" @click="save">Save Budget</Button>
      </div>
      <p v-if="budget.paid" style="color: var(--muted); font-size: 0.85em; margin-bottom: 0">
        Costs are estimates from token counts and list prices. You are warned at 80% and at 100%. Analysis you start
        yourself still runs after a confirmation, and Security Assistant questions count too.
      </p>
    </template>
  </Card>
</template>
