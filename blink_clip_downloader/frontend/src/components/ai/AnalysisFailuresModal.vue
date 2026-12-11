<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import Dialog from 'primevue/dialog'
import { getFailedAnalysisQueue } from '../../api/ai'
import type { AnalysisFailure } from '../../api/types'
import { fmtTs } from '../../api/constants'
import LoadingIndicator from '../layout/LoadingIndicator.vue'
import ErrorDetailDialog from '../layout/ErrorDetailDialog.vue'

const emit = defineEmits<{ close: [] }>()

const loading = ref(true)
const failures = ref<AnalysisFailure[]>([])
const selected = ref<AnalysisFailure | null>(null)

/** The longest the list's one-line summary gets; the full text is one click away. */
const SUMMARY_CHARS = 140

/** The error's first line, shortened, so a long provider message does not bury the rest of the list. */
function summarize(message: string): string {
  const first = message.split('\n').find((line) => line.trim()) ?? ''
  const line = first.trim()
  return line.length > SUMMARY_CHARS ? `${line.slice(0, SUMMARY_CHARS - 1)}…` : line || 'Unknown error'
}

const selectedDetails = computed(() => {
  const item = selected.value
  if (!item) return []
  return [
    { label: 'Camera', value: item.camera },
    { label: 'Clip', value: item.clip_id },
    { label: 'Failed', value: fmtTs(item.completed_at) },
    { label: 'Retries', value: String(item.retry_count || 0) },
  ]
})

async function load() {
  loading.value = true
  try {
    failures.value = await getFailedAnalysisQueue()
  } catch {
    failures.value = []
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <Dialog
    :visible="true"
    modal
    dismissable-mask
    header="Failed Analyses"
    :style="{ width: '38rem' }"
    :draggable="false"
    @update:visible="emit('close')"
  >
    <div v-if="loading" style="padding: 1rem"><LoadingIndicator /></div>
    <p v-else-if="!failures.length" style="color: var(--muted); font-size: 0.85rem">No failed analyses.</p>
    <div v-else class="failure-list">
      <div v-for="item in failures" :key="item.clip_id" class="failure-row">
        <div class="failure-row-header">
          <span class="failure-camera">{{ item.camera }}</span>
          <span class="failure-time">{{ fmtTs(item.completed_at) }}</span>
        </div>
        <button
          type="button"
          class="failure-message"
          :aria-label="`Show the full error for ${item.camera}`"
          @click="selected = item"
        >
          <span class="failure-summary">{{ summarize(item.error_message) }}</span>
          <span class="failure-more">Show full error</span>
        </button>
        <span v-if="item.retry_count" class="failure-retries">Retried {{ item.retry_count }}×</span>
      </div>
    </div>
  </Dialog>

  <ErrorDetailDialog
    v-if="selected"
    :header="`Analysis failed — ${selected.camera}`"
    :error="selected.error_message || 'Unknown error'"
    :details="selectedDetails"
    copied-message="Error copied"
    @close="selected = null"
  />
</template>

<style scoped>
.failure-list {
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
  max-height: 60vh;
  overflow-y: auto;
}

.failure-row {
  padding: 0.6rem 0.7rem;
  background: var(--card-hover);
  border: 1px solid var(--border);
  border-radius: 6px;
}

.failure-row-header {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.6rem;
  flex-wrap: wrap;
}

.failure-camera {
  font-size: 0.85rem;
  font-weight: 600;
}

.failure-time {
  font-size: 0.75rem;
  color: var(--muted);
}

.failure-message {
  display: block;
  width: 100%;
  margin: 0.35rem 0 0;
  padding: 0.3rem 0.4rem;
  background: none;
  border: 1px solid transparent;
  border-radius: 4px;
  font: inherit;
  font-size: 0.82rem;
  color: var(--danger);
  text-align: left;
  cursor: pointer;
}

.failure-message:hover,
.failure-message:focus-visible {
  border-color: var(--border);
  background: var(--card);
}

.failure-summary {
  display: block;
  overflow-wrap: anywhere;
}

.failure-more {
  display: block;
  margin-top: 0.2rem;
  font-size: 0.72rem;
  color: var(--accent);
  text-decoration: underline;
}

.failure-retries {
  display: inline-block;
  margin-top: 0.35rem;
  font-size: 0.72rem;
  color: var(--muted);
}
</style>
