<script setup lang="ts">
import { computed, ref } from 'vue'
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import InputText from 'primevue/inputtext'
import Message from 'primevue/message'
import { describeApiError } from '../../api/client'
import { tagClips } from '../../api/clips'
import { normalizeTag } from './clipTags'

const props = defineProps<{ clipIds: string[]; availableTags: string[] }>()
const emit = defineEmits<{ close: []; tagged: [result: { tagged: string[]; missing: string[] }] }>()

const input = ref('')
const saving = ref(false)
const error = ref('')
const tag = computed(() => normalizeTag(input.value))

async function apply() {
  if (!tag.value || saving.value) return
  saving.value = true
  error.value = ''
  try {
    emit('tagged', await tagClips(props.clipIds, tag.value))
  } catch (err) {
    error.value = describeApiError(err, 'Could not tag the clips.')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <Dialog
    :visible="true"
    modal
    :closable="!saving"
    :close-on-escape="!saving"
    :header="`Tag ${clipIds.length} clip(s)`"
    :style="{ width: '26rem' }"
    :breakpoints="{ '640px': '95vw' }"
    :draggable="false"
    class="bulk-tag-dialog"
    @update:visible="emit('close')"
  >
    <label class="bulk-tag-label" for="bulk-tag-input">Tag to add. The clips keep the tags they have.</label>
    <InputText
      id="bulk-tag-input"
      v-model="input"
      fluid
      autocomplete="off"
      :disabled="saving"
      placeholder="delivery"
      @keydown.enter="apply"
    />
    <div v-if="availableTags.length" class="bulk-tag-existing">
      <Button
        v-for="existing in availableTags"
        :key="existing"
        :label="existing"
        size="small"
        severity="secondary"
        outlined
        :disabled="saving"
        @click="input = existing"
      />
    </div>
    <Message v-if="error" severity="error" :closable="false" size="small">{{ error }}</Message>
    <template #footer>
      <Button label="Cancel" severity="secondary" text :disabled="saving" @click="emit('close')" />
      <Button :label="saving ? 'Adding…' : 'Add tag'" :disabled="!tag || saving" @click="apply" />
    </template>
  </Dialog>
</template>

<style scoped>
.bulk-tag-label {
  display: block;
  margin-bottom: 0.4rem;
}
.bulk-tag-existing {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
  margin-top: 0.6rem;
  max-height: 9rem;
  overflow-y: auto;
}
</style>
