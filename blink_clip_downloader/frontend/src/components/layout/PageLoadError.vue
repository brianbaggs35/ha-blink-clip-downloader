<script setup lang="ts">
// Shown where a part of the app should be when its file could not be fetched:
// usually an add-on update has replaced the files this open page asks for, and
// only loading the page again gets the new ones.
import Button from 'primevue/button'
import Message from 'primevue/message'
import { reloadPage } from './reloadPage'

// The async loader hands its error to this component, which has no use for it.
defineOptions({ inheritAttrs: false })
</script>

<template>
  <div class="chunk-error" data-testid="chunk-error">
    <Message severity="warn" :closable="false">
      <p class="chunk-error-text">
        This part of the app could not be loaded. The add-on may have been updated, or the connection dropped.
      </p>
      <Button size="small" label="Reload the page" @click="reloadPage" />
    </Message>
  </div>
</template>

<style scoped>
.chunk-error {
  padding: 1rem;
}
.chunk-error-text {
  margin: 0 0 0.6rem;
}
</style>
