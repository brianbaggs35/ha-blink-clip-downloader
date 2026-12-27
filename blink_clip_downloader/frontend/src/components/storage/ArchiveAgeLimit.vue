<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import Button from 'primevue/button'
import Card from 'primevue/card'
import InputNumber from 'primevue/inputnumber'
import Message from 'primevue/message'
import { fmtSize } from '../../api/constants'
import { getArchiveAgeLimit, previewArchiveAgeLimit, saveArchiveAgeLimit } from '../../api/storage'
import type { ArchiveAgeLimit, ArchiveExpiry } from '../../api/types'
import { useConfirm } from '../../composables/useConfirm'
import { useRefreshStore } from '../../stores/refresh'
import { useToastStore } from '../../stores/toast'
import LoadingIndicator from '../layout/LoadingIndicator.vue'

const toast = useToastStore()
const confirm = useConfirm()
const refresh = useRefreshStore()

const loading = ref(true)
const failed = ref(false)
const saving = ref(false)
const limit = ref<ArchiveAgeLimit | null>(null)
const days = ref<number | null>(0)

async function load(keepTyped = false) {
  try {
    const data = await getArchiveAgeLimit()
    const typed = limit.value?.available && days.value !== limit.value.retention_days
    limit.value = data
    if (data.available && !(keepTyped && typed)) days.value = data.retention_days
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
  // A new clip's refresh must not undo a value that is not saved yet.
  () => void load(true),
)

function counted(due: ArchiveExpiry): string {
  return `${due.archives} monthly archive(s) (${due.clips} clip(s), ${fmtSize(due.bytes) || '0 KB'})`
}

/** What the saved limit does, in words. */
function describe(data: Extract<ArchiveAgeLimit, { available: true }>): string[] {
  if (!data.retention_days) return ['Every archive is kept.']
  const lines = [
    data.due.archives
      ? `${counted(data.due)} will be deleted at the next check for new clips.`
      : 'No archive is due for deletion.',
  ]
  if (data.due.kept_archives) {
    const clip = data.keep_suspicious ? 'a starred or suspicious clip' : 'a starred clip'
    lines.push(
      `Older archive(s) kept: ${data.due.kept_archives}. Each holds ${clip}, one waiting for Google Drive, ` +
        'or one restored from a backup without its file.',
    )
  }
  return lines
}

/** Ask before saving a limit that would delete something. */
async function agreed(entered: number): Promise<boolean> {
  if (!entered) return true
  const due = await previewArchiveAgeLimit(entered)
  if (!due.archives) return true
  return confirm(
    `Saving deletes ${counted(due)} at the next check for new clips. They cannot be brought back. ` +
      'Google Drive backups are not touched.',
    'Delete old archives?',
  )
}

async function save() {
  saving.value = true
  try {
    // An emptied box means "no limit", the same as zero.
    const entered = days.value ?? 0
    if (!(await agreed(entered))) return
    await saveArchiveAgeLimit(entered)
    toast.show('Archive age limit saved')
    await load()
  } catch {
    toast.show('Could not save the archive age limit', true)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <Card class="age-limit-card">
    <template #title>Archive Age Limit</template>
    <template #subtitle>
      Delete a monthly archive and its clips for good once the whole month is older than this. 0 keeps every archive.
    </template>
    <template #content>
      <LoadingIndicator v-if="loading" />
      <Message v-else-if="failed" severity="error" :closable="false">Could not load the archive age limit.</Message>
      <Message v-else-if="!limit?.available" severity="info" :closable="false">
        An archive age limit needs the clip library (the enable_library_db option).
      </Message>
      <template v-else>
        <label class="field-label" for="archive-age-limit-days">Delete archives older than (days)</label>
        <div class="age-limit-row">
          <InputNumber v-model="days" input-id="archive-age-limit-days" :min="0" :max="3650" />
          <Button size="small" :disabled="saving" :loading="saving" label="Save Age Limit" @click="save" />
        </div>
        <p v-for="line in describe(limit)" :key="line" class="muted-note">{{ line }}</p>
      </template>
    </template>
  </Card>
</template>

<style scoped>
.field-label {
  display: block;
  font-size: 0.82rem;
  color: var(--muted);
  margin-bottom: 0.3rem;
}

.age-limit-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.75rem;
}

.muted-note {
  color: var(--muted);
  font-size: 0.85rem;
  margin-top: 0.5rem;
}
</style>
