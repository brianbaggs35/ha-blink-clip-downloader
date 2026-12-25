<script setup lang="ts">
// A tab's introduction. On a phone it is cut to three lines, with a button to
// read the rest, so the controls below it are on the first screen.
import { onBeforeUnmount, onMounted, ref, useId, useTemplateRef } from 'vue'

const text = useTemplateRef<HTMLParagraphElement>('text')
const textId = useId()
const expanded = ref(false)
const cut = ref(false)
let observer: ResizeObserver | undefined

/** Whether the cut hides anything. Opened, there is no cut to measure. */
function measure() {
  const element = text.value
  if (element && !expanded.value) cut.value = element.scrollHeight > element.clientHeight + 1
}

// Also fires when a tab that was hidden is shown, and when the phone is turned.
onMounted(() => {
  observer = new ResizeObserver(measure)
  observer.observe(text.value as HTMLParagraphElement)
})
onBeforeUnmount(() => observer?.disconnect())
</script>

<template>
  <div class="page-intro">
    <p :id="textId" ref="text" class="page-intro-text" :class="{ 'is-cut': !expanded }"><slot /></p>
    <button
      v-if="cut"
      type="button"
      class="page-intro-toggle"
      :aria-expanded="expanded"
      :aria-controls="textId"
      @click="expanded = !expanded"
    >
      {{ expanded ? 'Show less' : 'Show more' }}
    </button>
  </div>
</template>
