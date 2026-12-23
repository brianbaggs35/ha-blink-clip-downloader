<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import Card from 'primevue/card'
import Message from 'primevue/message'
import ProgressBar from 'primevue/progressbar'
import { fmtSize } from '../../api/constants'
import { getProtectionSummary, type ProtectedUsage, type ProtectionSummary } from '../../api/protection'
import { useRefreshStore } from '../../stores/refresh'
import LoadingIndicator from '../layout/LoadingIndicator.vue'

const refresh = useRefreshStore()

const loading = ref(true)
const failed = ref(false)
const summary = ref<ProtectionSummary | null>(null)

async function load() {
  try {
    summary.value = await getProtectionSummary()
    failed.value = false
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}

onMounted(() => void load())
watch(
  () => refresh.tick,
  () => void load(),
)

function size(bytes: number): string {
  return fmtSize(bytes) || '0 MB'
}

function clips(usage: ProtectedUsage): string {
  return `${usage.count} ${usage.count === 1 ? 'clip' : 'clips'}, ${size(usage.bytes)}`
}

const usedPercent = computed(() => {
  const s = summary.value
  if (!s?.quota_bytes) return 0
  return Math.min(100, Math.round((s.used_bytes / s.quota_bytes) * 100))
})

const deletesOldest = computed(() => summary.value?.full_action === 'delete_oldest')

const whenFull = computed(() => {
  if (!summary.value?.quota_bytes) return 'No size limit is set'
  return deletesOldest.value ? 'Delete the oldest unprotected clips' : 'Pause downloading; nothing is deleted'
})
</script>

<template>
  <Card class="protection-card">
    <template #content>
      <LoadingIndicator v-if="loading" />
      <Message v-else-if="failed" severity="error" :closable="false">
        Could not load what is protected from cleanup.
      </Message>
      <Message v-else-if="!summary?.available" severity="info" :closable="false">
        Protecting clips needs the clip library (the enable_library_db option).
      </Message>
      <template v-else>
        <p class="protection-usage">
          Download folder: <strong>{{ size(summary.used_bytes) }}</strong>
          <template v-if="summary.quota_bytes"> of {{ size(summary.quota_bytes) }}</template>
          · <strong>{{ size(summary.protected.bytes) }}</strong> protected from cleanup
        </p>
        <ProgressBar
          v-if="summary.quota_bytes"
          :value="usedPercent"
          :show-value="false"
          class="protection-bar"
          aria-label="Storage limit used"
        />

        <dl class="protection-list">
          <dt>Starred clips</dt>
          <dd>Always kept ({{ clips(summary.starred) }})</dd>
          <dt>Suspicious clips</dt>
          <dd v-if="summary.keep_suspicious">Kept ({{ clips(summary.suspicious) }})</dd>
          <dd v-else>Not kept</dd>
          <template v-if="summary.pending_upload.count">
            <dt>Waiting for Google Drive</dt>
            <dd>Kept until uploaded ({{ clips(summary.pending_upload) }})</dd>
          </template>
          <dt>At the storage limit</dt>
          <dd>{{ whenFull }}</dd>
        </dl>

        <Message v-if="deletesOldest && summary.quota_bytes" severity="warn" :closable="false">
          Clips deleted to make room are gone for good. Monthly archives are not deleted this way.
        </Message>
        <p class="protection-hint">
          Star a clip in the Library to keep it. To change the rest, use "Keep Suspicious Clips" and "When Storage Is
          Full" in the add-on's Configuration tab.
        </p>
      </template>
    </template>
  </Card>
</template>

<style scoped>
.protection-usage {
  margin-bottom: 0.5rem;
}

.protection-bar {
  height: 0.5rem;
}

.protection-list {
  display: grid;
  grid-template-columns: minmax(0, 12rem) minmax(0, 1fr);
  gap: 0.4rem 1rem;
  margin: 1rem 0;
}

.protection-list dt {
  font-weight: 600;
}

.protection-list dd {
  margin: 0;
  overflow-wrap: anywhere;
}

.protection-hint {
  color: var(--muted);
  font-size: 0.85rem;
  margin-top: 0.75rem;
}

@media (max-width: 480px) {
  .protection-list {
    grid-template-columns: minmax(0, 1fr);
    gap: 0.15rem;
  }

  .protection-list dd {
    margin-bottom: 0.5rem;
  }
}
</style>
