<script setup lang="ts">
import Dialog from 'primevue/dialog'
import Button from 'primevue/button'
import { copyText } from '../../composables/useCopyText'

export interface ErrorDetail {
  label: string
  value: string
}

const props = withDefaults(
  defineProps<{
    /** Dialog title. */
    header: string
    /** The full error text, shown as written and copied as written. */
    error: string
    /** Short facts about what failed (camera, time, ...), shown above the error. */
    details?: ErrorDetail[]
    /** What the toast says once the error is on the clipboard. */
    copiedMessage?: string
  }>(),
  { details: () => [], copiedMessage: 'Error copied' },
)

const emit = defineEmits<{ close: [] }>()

function copyError() {
  return copyText(props.error, props.copiedMessage)
}
</script>

<template>
  <Dialog
    :visible="true"
    modal
    dismissable-mask
    :header="header"
    :style="{ width: '40rem', maxWidth: 'calc(100vw - 1.5rem)' }"
    :draggable="false"
    @update:visible="emit('close')"
  >
    <dl v-if="details.length" class="error-detail-facts">
      <template v-for="item in details" :key="item.label">
        <dt>{{ item.label }}</dt>
        <dd>{{ item.value }}</dd>
      </template>
    </dl>
    <pre class="error-detail-text" tabindex="0" aria-label="Full error">{{ error }}</pre>
    <template #footer>
      <Button size="small" severity="secondary" outlined @click="copyError">📋 Copy error</Button>
    </template>
  </Dialog>
</template>

<style scoped>
.error-detail-facts {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 0.2rem 0.8rem;
  margin: 0 0 0.8rem;
  font-size: 0.82rem;
}

.error-detail-facts dt {
  color: var(--muted);
}

.error-detail-facts dd {
  margin: 0;
  overflow-wrap: anywhere;
}

.error-detail-text {
  margin: 0;
  padding: 0.7rem 0.8rem;
  max-height: 50vh;
  overflow: auto;
  background: var(--card-hover);
  border: 1px solid var(--border);
  border-radius: 6px;
  color: var(--danger);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.78rem;
  line-height: 1.45;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
