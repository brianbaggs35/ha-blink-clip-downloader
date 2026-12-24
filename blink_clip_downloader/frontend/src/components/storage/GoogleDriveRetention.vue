<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import Button from 'primevue/button'
import Card from 'primevue/card'
import InputNumber from 'primevue/inputnumber'
import Message from 'primevue/message'
import Select from 'primevue/select'
import { getGDriveRetention, previewGDriveRetention, saveGDriveRetention } from '../../api/gdrive'
import type { GDriveCleanupPreview, GDriveCleanupRules, GDriveLimitAction, GDriveRetention } from '../../api/types'
import { fmtSize, fmtTs } from '../../api/constants'
import { useConfirm } from '../../composables/useConfirm'
import { useToastStore } from '../../stores/toast'
import LoadingIndicator from '../layout/LoadingIndicator.vue'

const LIMIT_ACTION_OPTIONS: { label: string; value: GDriveLimitAction }[] = [
  { label: 'Stop uploading (delete nothing)', value: 'stop' },
  { label: 'Delete the oldest backups', value: 'delete_oldest' },
]

defineProps<{
  /** The upload queue says the size limit is holding backups back. */
  limitReached: boolean
}>()

const toast = useToastStore()
const confirm = useConfirm()

const loading = ref(true)
const failed = ref(false)
const saving = ref(false)
const retention = ref<GDriveRetention | null>(null)

const days = ref<number | null>(0)
const sizeGb = ref<number | null>(0)
const limitAction = ref<GDriveLimitAction>('stop')

function size(bytes: number): string {
  return fmtSize(bytes) || '0 KB'
}

const usageText = computed(() => {
  const usage = retention.value?.usage
  if (!usage) return ''
  const total = `Backups in this folder: ${usage.files} file(s), ${size(usage.bytes)}.`
  if (!usage.protected_files) return total
  return `${total} ${usage.protected_files} of them (${size(usage.protected_bytes)}) belong to protected clips and are never deleted.`
})

const lastCleanupText = computed(() => {
  const last = retention.value?.last_cleanup
  if (!last) return ''
  return `Last cleanup moved ${last.files} backup(s) (${size(last.bytes)}) to Drive's trash, ${fmtTs(last.at)}.`
})

/** Re-reads the saved rules and what the backup folder holds now. */
async function load() {
  try {
    const data = await getGDriveRetention()
    retention.value = data
    days.value = data.retention_days
    sizeGb.value = data.max_size_gb
    limitAction.value = data.limit_action
    failed.value = false
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}

/** An emptied box means "no limit", the same as zero. */
function entered(): GDriveCleanupRules {
  return {
    retention_days: days.value ?? 0,
    max_size_gb: sizeGb.value ?? 0,
    limit_action: limitAction.value,
  }
}

/** Ask before saving rules that would delete something straight away. */
async function agreed(rules: GDriveCleanupRules): Promise<boolean> {
  const canDelete = rules.retention_days > 0 || (rules.max_size_gb > 0 && rules.limit_action === 'delete_oldest')
  if (!canDelete) return true
  const preview: GDriveCleanupPreview = await previewGDriveRetention(rules)
  if (!preview.available) {
    return confirm(
      'The backup folder could not be read, so there is no count of what these rules would delete. Save them anyway?',
      'Delete old backups?',
    )
  }
  if (!preview.delete_files) return true
  return confirm(
    `Saving moves ${preview.delete_files} backup(s) (${size(preview.delete_bytes ?? 0)}) to Google Drive's trash now. ` +
      'Google keeps trashed files for about 30 days, and they use your storage until then.',
    'Delete old backups?',
  )
}

async function save() {
  saving.value = true
  try {
    const rules = entered()
    if (!(await agreed(rules))) return
    await saveGDriveRetention(rules)
    toast.show('Cleanup rules saved')
    await load()
  } catch {
    toast.show('Could not save the cleanup rules', true)
  } finally {
    saving.value = false
  }
}

onMounted(load)
defineExpose({ reload: load })
</script>

<template>
  <Card class="gdrive-retention-card">
    <template #title>Backup Cleanup</template>
    <template #subtitle>
      Limits for the clips this add-on uploaded to the backup folder. Nothing else in your Drive is touched. A starred
      clip's backup is never deleted, nor a suspicious one's while Keep Suspicious Clips is on. Both limits are off at
      0.
    </template>
    <template #content>
      <div v-if="loading" class="retention-status"><LoadingIndicator /></div>
      <Message v-else-if="failed" severity="error" :closable="false">Could not load the cleanup rules.</Message>
      <template v-else>
        <Message v-if="limitReached" severity="warn" :closable="false">
          The size limit is reached, so new backups are waiting. Raise the limit or let it delete the oldest backups.
          Protected backups are never deleted, so if they fill the limit on their own, raise it.
        </Message>

        <label class="field-label" for="gdrive-retention-days">Delete backups older than (days)</label>
        <InputNumber
          v-model="days"
          input-id="gdrive-retention-days"
          class="retention-input"
          :min="0"
          :max="3650"
          fluid
        />
        <label class="field-label" for="gdrive-max-size">Size limit for backups (GB)</label>
        <InputNumber
          v-model="sizeGb"
          input-id="gdrive-max-size"
          class="retention-input"
          :min="0"
          :max="100000"
          :max-fraction-digits="2"
          fluid
        />
        <label id="gdrive-limit-action-label" class="field-label" for="gdrive-limit-action">
          When the size limit is reached
        </label>
        <Select
          v-model="limitAction"
          input-id="gdrive-limit-action"
          aria-labelledby="gdrive-limit-action-label"
          class="retention-input"
          :options="LIMIT_ACTION_OPTIONS"
          option-label="label"
          option-value="value"
          :disabled="!sizeGb"
        />
        <p class="muted-note">
          A backup's age counts from the day it was uploaded. Deleted backups go to Google Drive's trash.
        </p>
        <p v-if="usageText" class="muted-note">{{ usageText }}</p>
        <p v-else class="muted-note">The backup folder could not be read just now.</p>
        <p v-if="lastCleanupText" class="muted-note">{{ lastCleanupText }}</p>

        <Button size="small" :disabled="saving" :loading="saving" label="Save Cleanup Rules" @click="save" />
      </template>
    </template>
  </Card>
</template>

<style scoped>
.retention-status {
  padding: 1rem;
}

.field-label {
  display: block;
  font-size: 0.82rem;
  color: var(--muted);
  margin: 0.6rem 0 0.3rem;
}

.retention-input {
  width: 100%;
  margin-bottom: 0.4rem;
}

.muted-note {
  color: var(--muted);
  font-size: 0.85rem;
}
</style>
