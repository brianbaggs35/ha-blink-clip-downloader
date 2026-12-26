<script setup lang="ts">
// What the rules kept quiet, so nothing is missed without anyone knowing.
import Button from 'primevue/button'
import { fmtTs } from '../../api/constants'
import type { HeldAlert } from '../../api/types'
import { useClipViewerStore } from '../../stores/clipViewer'
import SettingsCard from '../common/SettingsCard.vue'

defineProps<{ held: HeldAlert[] }>()

const REASONS: Record<HeldAlert['reason'], string> = {
  muted: 'muted',
  quiet_hours: 'quiet hours',
  severity: 'below the minimum severity',
  someone_home: 'someone was home',
}

const viewer = useClipViewerStore()
</script>

<template>
  <SettingsCard
    title="Held back"
    subtitle="The last alerts these rules did not send. Each clip was still analyzed and is in the Library."
  >
    <p v-if="!held.length" class="held-none">No alert has been held back.</p>
    <ul v-else class="held-list">
      <li v-for="alert in held" :key="`${alert.clip_id}-${alert.at}`">
        <span>
          <strong>{{ alert.camera }}</strong> · {{ fmtTs(alert.at) }} · {{ REASONS[alert.reason] ?? alert.reason }}
          <template v-if="alert.severity"> · {{ alert.severity }}</template>
        </span>
        <Button
          label="Open clip"
          size="small"
          severity="secondary"
          outlined
          :aria-label="`Open clip from ${alert.camera} at ${fmtTs(alert.at)}`"
          @click="viewer.requestOpen(alert.clip_id)"
        />
      </li>
    </ul>
  </SettingsCard>
</template>

<style scoped>
.held-none {
  margin: 0;
  color: var(--muted);
}
.held-list {
  list-style: none;
  margin: 0;
  padding: 0;
  max-height: 22rem;
  overflow-y: auto;
}
.held-list li {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  padding: 0.6rem 0;
  border-top: 1px solid var(--border);
  overflow-wrap: anywhere;
}
</style>
