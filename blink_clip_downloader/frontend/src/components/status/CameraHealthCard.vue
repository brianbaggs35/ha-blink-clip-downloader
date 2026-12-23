<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import Card from 'primevue/card'
import { getCameraHealth } from '../../api/cameraHealth'
import type { CameraHealth, CameraHealthDevice } from '../../api/types'
import { useRefreshStore } from '../../stores/refresh'

const health = ref<CameraHealth | null>(null)
const refresh = useRefreshStore()

let requestSeq = 0

async function load() {
  const seq = ++requestSeq
  try {
    const result = await getCameraHealth()
    if (seq === requestSeq) health.value = result
  } catch {
    // The rest of the Status tab stands on its own: keep what was shown.
  }
}

const TONES = { healthy: 'ok', offline: 'err', weak_wifi: 'warn', module_offline: 'warn', unknown: '' }

/** The time alone for today, with the day for anything older. */
function shortTime(ts: string): string {
  const at = new Date(ts)
  const time = { hour: 'numeric', minute: '2-digit' } as const
  return at.toDateString() === new Date().toDateString()
    ? at.toLocaleTimeString([], time)
    : at.toLocaleString([], { month: 'short', day: 'numeric', ...time })
}

function describe(device: CameraHealthDevice): string {
  const since = device.since ? ` since ${shortTime(device.since)}` : ''
  const signal = device.wifi ? ` (${device.wifi})` : ''
  switch (device.status) {
    case 'healthy':
      return 'Healthy'
    case 'offline':
      return `Offline${since}`
    case 'weak_wifi':
      return `Weak Wi-Fi${signal}${since}`
    case 'module_offline':
      return 'Sync Module offline'
    default:
      return 'Not reported'
  }
}

onMounted(load)
watch(() => refresh.tick, load)
</script>

<template>
  <Card v-if="health?.devices?.length" data-testid="camera-health">
    <template #title><h3 style="margin: 0; font: inherit; color: inherit">🩺 Camera Health</h3></template>
    <template #content>
      <div v-for="device in health.devices" :key="`${device.kind}:${device.name}`" class="status-row">
        <span class="lbl">{{ device.kind === 'sync_module' ? `Sync Module ${device.name}` : device.name }}</span>
        <span class="val wrap" :class="TONES[device.status]">{{ describe(device) }}</span>
      </div>
      <p class="health-note">
        <template v-if="health.alerts_enabled">
          An alert is sent once a problem has lasted {{ health.wait_minutes }} minutes.
        </template>
        <template v-else>
          Alerts are off. Turn on Enable Camera Health Alerts in the add-on's configuration to be told about a problem.
        </template>
      </p>
    </template>
  </Card>
</template>

<style scoped>
.health-note {
  margin: 0.6rem 0 0;
  font-size: 0.75rem;
  color: var(--muted);
}
</style>
