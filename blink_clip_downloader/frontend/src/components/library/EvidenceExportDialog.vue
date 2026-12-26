<script setup lang="ts">
import { ref } from 'vue'
import Button from 'primevue/button'
import Checkbox from 'primevue/checkbox'
import Dialog from 'primevue/dialog'
import Message from 'primevue/message'
import Textarea from 'primevue/textarea'
import { describeApiError } from '../../api/client'
import { EVIDENCE_NOTE_MAX, exportEvidence, type ZipExport } from '../../api/clips'
import { saveBlob } from '../backup/saveBlob'

const props = defineProps<{ clipIds: string[] }>()
const emit = defineEmits<{ close: []; exported: [result: ZipExport] }>()

const note = ref('')
// Both off until ticked: what goes to someone else is chosen, not assumed.
const includeAi = ref(false)
const includeNames = ref(false)
const building = ref(false)
const error = ref('')

async function create() {
  building.value = true
  error.value = ''
  try {
    const result = await exportEvidence(props.clipIds, {
      includeAi: includeAi.value,
      includeNames: includeNames.value,
      note: note.value,
    })
    saveBlob(result.blob, 'blink-evidence.zip')
    emit('exported', result)
  } catch (err) {
    error.value = describeApiError(err, 'Could not make the evidence package.')
  } finally {
    building.value = false
  }
}
</script>

<template>
  <Dialog
    :visible="true"
    modal
    :closable="!building"
    :close-on-escape="!building"
    :header="`Export evidence for ${clipIds.length} clip(s)`"
    :style="{ width: '34rem' }"
    :breakpoints="{ '640px': '95vw' }"
    :draggable="false"
    class="evidence-dialog"
    @update:visible="emit('close')"
  >
    <p class="evidence-intro">
      One ZIP for the police or an insurer: the original videos, a still from each, a report that opens offline, and
      checksums that show whether a file has changed since the export.
    </p>

    <label class="evidence-label" for="evidence-note">Notes to put in the report (optional)</label>
    <Textarea
      id="evidence-note"
      v-model="note"
      rows="4"
      auto-resize
      fluid
      :maxlength="EVIDENCE_NOTE_MAX"
      :disabled="building"
      placeholder="What happened, when you noticed, a case or claim number…"
    />

    <div class="evidence-option">
      <Checkbox v-model="includeAi" input-id="evidence-ai" binary :disabled="building" />
      <div>
        <label for="evidence-ai">Include AI descriptions</label>
        <small>Written by a model and labelled as automatic. They can be wrong.</small>
      </div>
    </div>
    <div class="evidence-option">
      <Checkbox v-model="includeNames" input-id="evidence-names" binary :disabled="building" />
      <div>
        <label for="evidence-names">Include names of recognized household members</label>
        <small>
          When off, enrolled names in the add-on’s text are replaced with “a household member”. Your notes and camera
          names are left as they are. The videos and stills show whoever was in view.
        </small>
      </div>
    </div>

    <Message v-if="error" severity="error" :closable="false" size="small">{{ error }}</Message>

    <template #footer>
      <Button label="Cancel" size="small" severity="secondary" text :disabled="building" @click="emit('close')" />
      <Button :label="building ? 'Creating…' : 'Create package'" size="small" :loading="building" @click="create" />
    </template>
  </Dialog>
</template>

<style scoped>
.evidence-intro {
  color: var(--muted);
  font-size: 0.85rem;
  margin: 0 0 0.9rem;
}

.evidence-label {
  display: block;
  font-size: 0.85rem;
  font-weight: 600;
  margin-bottom: 0.35rem;
}

.evidence-option {
  display: flex;
  gap: 0.6rem;
  align-items: flex-start;
  margin-top: 0.9rem;
}

.evidence-option label {
  display: block;
  font-size: 0.9rem;
}

.evidence-option small {
  display: block;
  color: var(--muted);
  font-size: 0.8rem;
}
</style>
