<script setup lang="ts">
import Card from 'primevue/card'
import Message from 'primevue/message'
import Panel from 'primevue/panel'
import ProgressSpinner from 'primevue/progressspinner'
import Tag from 'primevue/tag'
import ToggleSwitch from 'primevue/toggleswitch'
import ClipCard from '../library/ClipCard.vue'
import type { ClipListItem, SyncModuleCamera, SyncModuleInfo } from '../../api/types'
import { cameraKey } from './cameraKey'
import SyncModuleCameraCard from './SyncModuleCameraCard.vue'

defineProps<{
  module: SyncModuleInfo
  pending: boolean
  pendingCameras: Set<string>
  localStorageClips: ClipListItem[]
}>()
const emit = defineEmits<{
  'toggle-module': [armed: boolean]
  'toggle-camera': [camera: SyncModuleCamera, armed: boolean]
  'clip-click': [clip: ClipListItem]
}>()
</script>

<template>
  <Card
    class="sync-module-card"
    :class="{
      'sync-module-armed': module.armed,
      'sync-module-disarmed': !module.armed,
      'sync-module-pending': pending,
    }"
  >
    <template #content>
      <div class="sm-module-header">
        <div class="sm-module-title">
          <strong>{{ module.name }}</strong>
          <Tag :severity="module.online ? 'success' : 'secondary'" :value="module.online ? 'Online' : 'Offline'" />
        </div>
        <div class="sm-module-arm">
          <span v-if="pending" class="sm-module-pending-label">
            <ProgressSpinner class="sm-module-spinner" :stroke-width="8" />
            Updating…
          </span>
          <Tag v-else :severity="module.armed ? 'success' : 'danger'" :value="module.armed ? 'Armed' : 'Disarmed'" />
          <ToggleSwitch
            :model-value="!!module.armed"
            :disabled="pending"
            :aria-label="`${module.armed ? 'Disarm' : 'Arm'} ${module.name}`"
            @update:model-value="emit('toggle-module', $event as boolean)"
          />
        </div>
      </div>

      <div class="sm-module-info">
        <span v-if="module.version" class="sm-module-info-item">Firmware {{ module.version }}</span>
        <span v-if="module.serial" class="sm-module-info-item">Serial {{ module.serial }}</span>
        <span v-if="module.local_storage" class="sm-module-info-item">
          {{ module.local_storage_full ? 'Local Storage full' : 'Local Storage active' }}
        </span>
        <span v-if="typeof module.usb_storage_used === 'number'" class="sm-module-info-item sm-usb-used">
          USB drive {{ module.usb_storage_used }}% used
        </span>
      </div>

      <Message v-if="module.local_storage_full" severity="warn" :closable="false" class="sm-usb-full">
        This Sync Module's USB drive is full, so Blink may not save new clips to it. Free up space or format the drive
        in the Blink app.
      </Message>
      <Message v-else-if="module.local_storage_nearly_full" severity="warn" :closable="false" class="sm-usb-full">
        This Sync Module's USB drive is nearly full. Free up space or format the drive in the Blink app before Blink can
        no longer save new clips to it.
      </Message>

      <p v-if="!module.cameras.length" class="muted-note">No cameras on this sync module.</p>
      <div v-else class="sm-camera-grid">
        <SyncModuleCameraCard
          v-for="cam in module.cameras"
          :key="cam.name"
          :camera="cam"
          :pending="pendingCameras.has(cameraKey(module.name, cam.name))"
          @update:armed="(armed) => emit('toggle-camera', cam, armed)"
        />
      </div>

      <Panel
        v-if="module.local_storage"
        :header="`Local Storage Clips (${localStorageClips.length})`"
        toggleable
        collapsed
        class="sm-local-storage-panel"
      >
        <p v-if="!localStorageClips.length" class="muted-note">
          No local-storage clips found yet. Make sure the add-on's <code>download_local_storage</code> Configuration
          option is enabled if this Sync Module has USB storage you'd like to sync.
        </p>
        <div v-else class="clip-grid">
          <ClipCard
            v-for="clip in localStorageClips"
            :key="clip.id"
            :clip="clip"
            :selected="false"
            :selectable="false"
            @click="emit('clip-click', clip)"
          />
        </div>
      </Panel>
    </template>
  </Card>
</template>

<style scoped>
.sync-module-card {
  border-top: 3px solid var(--border);
}

.sync-module-armed {
  border-top-color: var(--success);
}

.sync-module-disarmed {
  border-top-color: var(--danger);
}

.sync-module-pending {
  opacity: 0.85;
}

.sm-module-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.75rem;
  margin-bottom: 0.5rem;
}

.sm-module-title {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  font-size: 1.05rem;
}

.sm-module-arm {
  display: flex;
  align-items: center;
  gap: 0.6rem;
}

.sm-module-pending-label {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  font-size: 0.85rem;
  color: var(--muted);
}

.sm-module-spinner {
  width: 1.1rem;
  height: 1.1rem;
}

.sm-module-info {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem 1rem;
  color: var(--muted);
  font-size: 0.82rem;
  margin-bottom: 1rem;
}

.sm-usb-full {
  margin-bottom: 1rem;
}

.sm-camera-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(220px, 100%), 1fr));
  gap: 0.85rem;
}

.muted-note {
  color: var(--muted);
  font-size: 0.85rem;
}

.sm-local-storage-panel {
  margin-top: 1rem;
}
</style>
