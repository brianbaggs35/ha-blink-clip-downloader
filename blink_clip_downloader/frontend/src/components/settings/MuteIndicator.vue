<script setup lang="ts">
// Shown in the sidebar, on whatever tab is open, while alerts are muted.
import { computed, onMounted, onUnmounted } from 'vue'
import Button from 'primevue/button'
import AppIcon from '../icons/AppIcon.vue'
import { useAlertMutesStore } from '../../stores/alertMutes'

defineProps<{ compact?: boolean }>()
defineEmits<{ open: [] }>()

const store = useAlertMutesStore()

const description = computed(() => {
  const cameras = store.mutes.map((mute) => mute.camera || 'all cameras')
  return `Alerts muted for ${cameras.join(', ')}`
})

let pollTimer: ReturnType<typeof setInterval>
onMounted(() => {
  void store.load()
  pollTimer = setInterval(() => void store.load(), 30_000)
})
onUnmounted(() => clearInterval(pollTimer))
</script>

<template>
  <Button
    v-if="store.mutes.length"
    size="small"
    severity="warn"
    outlined
    class="app-nav-muted"
    data-testid="mute-indicator"
    :label="compact ? undefined : 'Alerts muted'"
    :title="description"
    :aria-label="description"
    @click="$emit('open')"
  >
    <template #icon><AppIcon name="notif-off" /></template>
  </Button>
</template>
