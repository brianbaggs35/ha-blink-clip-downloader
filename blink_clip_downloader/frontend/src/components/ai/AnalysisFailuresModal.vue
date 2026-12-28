<script setup lang="ts">
import { onMounted, ref } from 'vue'
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import { getFailedAnalysisQueue, retryFailedAnalyses } from '../../api/ai'
import { describeApiError } from '../../api/client'
import type { AnalysisFailure, AnalysisRetryResult } from '../../api/types'
import { fmtTs } from '../../api/constants'
import { useToastStore } from '../../stores/toast'
import LoadingIndicator from '../layout/LoadingIndicator.vue'
import ErrorDetailDialog from '../layout/ErrorDetailDialog.vue'

const emit = defineEmits<{ close: []; retried: [] }>()
const toast = useToastStore()

const loading = ref(true)
const busyId = ref<string | null>(null)
const retryingAll = ref(false)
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

function detailsFor(item: AnalysisFailure) {
  return [
    { label: 'Camera', value: item.camera },
    { label: 'Clip', value: item.clip_id },
    { label: 'Failed', value: fmtTs(item.completed_at) },
    { label: 'Retries', value: String(item.retry_count) },
  ]
}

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

const clips = (n: number) => `${n} ${n === 1 ? 'clip' : 'clips'}`

/** What a retry did, including the clips it could not take. */
function report({ retried, missing }: AnalysisRetryResult) {
  if (!retried && !missing) {
    toast.show('Nothing to retry — it is no longer in the failed list')
  } else if (!missing) {
    toast.show(`Queued ${clips(retried)} for analysis`)
  } else {
    const gone = `${clips(missing)} could not be retried: the video is no longer on disk (archived or deleted)`
    if (retried) toast.show(`Queued ${clips(retried)} for analysis. ${gone}`)
    else toast.show(gone, true)
  }
}

async function retry(clipId?: string) {
  if (clipId) busyId.value = clipId
  else retryingAll.value = true
  try {
    report(await retryFailedAnalyses(clipId))
    await load()
    emit('retried')
  } catch (error) {
    toast.show(describeApiError(error, 'Could not retry the analysis'), true)
  } finally {
    busyId.value = null
    retryingAll.value = false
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
    <template v-else>
      <div class="failure-actions">
        <Button
          size="small"
          severity="secondary"
          outlined
          label="Retry All"
          :loading="retryingAll"
          :disabled="retryingAll || busyId !== null"
          @click="retry()"
        />
      </div>
      <div class="failure-list">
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
          <div class="failure-row-footer">
            <span class="failure-retries">{{ item.retry_count ? `Retried ${item.retry_count}×` : '' }}</span>
            <Button
              size="small"
              severity="secondary"
              text
              label="Retry"
              :aria-label="`Retry the analysis for ${item.camera}`"
              :loading="busyId === item.clip_id"
              :disabled="retryingAll || busyId !== null"
              @click="retry(item.clip_id)"
            />
          </div>
        </div>
      </div>
    </template>
  </Dialog>

  <ErrorDetailDialog
    v-if="selected"
    :header="`Analysis failed — ${selected.camera}`"
    :error="selected.error_message || 'Unknown error'"
    :details="detailsFor(selected)"
    copied-message="Error copied"
    @close="selected = null"
  />
</template>

<style scoped>
.failure-actions {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 0.75rem;
}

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
  color: var(--accent-text);
  text-decoration: underline;
}

.failure-row-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.6rem;
}

.failure-retries {
  font-size: 0.72rem;
  color: var(--muted);
}
</style>
